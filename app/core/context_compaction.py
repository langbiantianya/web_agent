"""长会话记忆压缩（V4.15）。

现代 Agent 的上下文管理不只是「超预算就砍最旧的消息」——那会让用户很早说过的
约束、已经确认的结论永久消失。本模块把「摘要水位」之后的历史压成一段滚动
摘要：

- 只有未摘要历史超过 ``context_compact_trigger_tokens``（或消息数超过上限）才触发；
- 最近 ``context_compact_keep_tokens`` 的原文仍然保留，摘要只覆盖更早的消息；
- 摘要与水位一起写回 ``conversation``，下一次 run 直接从水位之后继续；
- 摘要调用复用工作流首个 Agent 的 LLM 连接，但不向用户事件流发出任何 token，
  失败时退回原来的裁剪逻辑，不阻断主流程。

这是一层**会话级记忆**，不是长期用户画像记忆；后者需要显式同意、检索与删除
策略，见 ``docs/design/TODO.md``。
"""

from __future__ import annotations

import asyncio
import copy
import logging
from typing import Any

from app.config.settings import settings
from app.core.agent_runner import AgentRunner
from app.core.errors import RunCancelled
from app.core.llm_endpoints import load_llm_endpoints
from app.core.sensitive import screen_text
from app.repo.conversation_repo import conversation_repo
from app.repo.message_repo import estimate_tokens, message_repo

logger = logging.getLogger(__name__)

SUMMARY_SYSTEM_PROMPT = """你是对话记忆压缩器。请把「已有摘要」和「新增对话」合并成一段新的摘要。

要求：
1. 保留用户的目标、约束、偏好、已经确认的事实与结论、未完成任务和重要工具结果；
2. 不要编造对话里没有的信息，不要输出解释或 Markdown 代码围栏；
3. 用紧凑的中文段落输出，控制在 1500 字以内；
4. 只输出更新后的摘要正文。"""


def build_summary_agent(base_agent: Any) -> Any:
    """基于工作流里的首个 Agent 造一个只用于摘要的临时 Agent 拷贝。"""
    agent = copy.copy(base_agent)
    agent.system_prompt = SUMMARY_SYSTEM_PROMPT
    agent.tools = []
    agent.skills = []
    agent.skill_mode = "eager"
    agent.max_tool_rounds = 1
    agent.temperature = 0.2
    agent.max_tokens = 1200
    agent.response_format = "text"
    agent.response_schema = None
    agent.extra_params = None
    agent.tool_policy = None
    return agent


def split_for_compaction(
    messages: list[Any],
    *,
    keep_tokens: int,
    max_keep_messages: int,
) -> tuple[list[Any], list[Any]]:
    """把消息切成「要摘要的旧消息」与「保留原文的最近消息」。"""
    if not messages:
        return [], []
    kept_rev: list[Any] = []
    used = 0
    for message in reversed(messages):
        cost = int(getattr(message, "token_count", 0) or 0) or estimate_tokens(
            getattr(message, "content", "")
        )
        if kept_rev and (used + cost > keep_tokens or len(kept_rev) >= max_keep_messages):
            break
        kept_rev.append(message)
        used += cost
    kept_rev.reverse()
    cut = len(messages) - len(kept_rev)
    return messages[:cut], kept_rev


def _transcript(messages: list[Any], max_chars: int = 24_000) -> str:
    """把旧消息压成给摘要器看的纯文本，超长时优先保留较新的部分。"""
    lines: list[str] = []
    for message in messages:
        role = str(getattr(message, "role", "") or "")
        content = str(getattr(message, "content", "") or "").strip()
        if not content:
            continue
        lines.append(f"[{role}] {content}")
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = "…（更早内容已省略）\n" + text[-max_chars:]
    return text


async def _summarize(
    agent: Any,
    previous_summary: str,
    messages: list[Any],
    *,
    hub: Any,
    run_id: int,
    is_cancelled: Any,
) -> str:
    """调用 LLM 生成新的滚动摘要；输出命中敏感词时拒绝落库。"""
    user_prompt = (
        f"已有摘要：\n{previous_summary.strip() or '（无）'}\n\n"
        f"新增对话：\n{_transcript(messages)}"
    )
    endpoints = await load_llm_endpoints(agent)
    runner = AgentRunner(
        agent=agent,
        node_id="__context_summary__",
        run_id=run_id,
        hub=hub,
        is_cancelled=is_cancelled,
        endpoints=endpoints,
        emit_events=False,
    )
    result = await runner.run(
        [
            {"role": "system", "content": SUMMARY_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        force_no_tools=True,
    )
    summary = (result.text or "").strip()
    if not summary:
        return ""
    verdict = await asyncio.to_thread(screen_text, summary)
    if verdict is not None and verdict.hit:
        logger.warning("会话摘要命中敏感词，放弃压缩（run %s）", run_id)
        return ""
    limit = max(200, settings.context_summary_max_chars)
    return summary[:limit]


async def compact_if_needed(
    db: Any,
    *,
    conversation_id: int,
    summary: str,
    upto_id: int,
    summary_agent: Any | None,
    hub: Any,
    run_id: int,
    is_cancelled: Any,
) -> tuple[str, int]:
    """超过阈值时压缩旧消息，返回最新的 ``(summary, upto_id)``。

    摘要失败不会抛出（除用户取消外），调用方继续走原有上下文裁剪；这样一次
    摘要端点的临时故障不会让用户的主对话直接失败。
    """
    if summary_agent is None or not settings.context_compact_enabled:
        return summary, upto_id

    # 审查 I19：以库里的最新摘要/水位为准（调用方传入的是计划阶段的快照，
    # 并发压缩可能已经推进过水位）。
    latest = await conversation_repo.get_summary_state(db, conversation_id)
    if latest is not None:
        summary, upto_id = latest

    messages = await message_repo.list_after(db, conversation_id, upto_id or 0)
    if not messages:
        return summary, upto_id
    total_tokens = sum(
        int(m.token_count or 0) or estimate_tokens(m.content or "") for m in messages
    )
    needs = (
        total_tokens > max(1, settings.context_compact_trigger_tokens)
        or len(messages) > max(1, settings.context_max_messages)
    )
    if not needs:
        return summary, upto_id

    max_keep = max(2, min(settings.context_max_messages // 2, 20))
    old_messages, kept = split_for_compaction(
        messages,
        keep_tokens=max(1, settings.context_compact_keep_tokens),
        max_keep_messages=max_keep,
    )
    if not old_messages or not kept:
        return summary, upto_id

    # 审查 I19：_summarize 里是完整的 LLM 调用，可能耗时数秒。必须先结束前面
    # 只读查询开启的事务/归还连接，不能开着事务调模型（长会话下会占满连接池）。
    await db.commit()

    try:
        new_summary = await _summarize(
            summary_agent,
            summary,
            old_messages,
            hub=hub,
            run_id=run_id,
            is_cancelled=is_cancelled,
        )
    except RunCancelled:
        raise
    except Exception:  # noqa: BLE001
        logger.warning("run %s 会话摘要失败，退回原文裁剪", run_id, exc_info=True)
        return summary, upto_id
    if not new_summary:
        return summary, upto_id

    new_upto = int(old_messages[-1].id)
    written = await conversation_repo.update_context_summary_cas(
        db, conversation_id, summary=new_summary, upto_id=new_upto
    )
    if not written:
        # 并发压缩已写入更高水位：不覆盖、不回退，返回库里的最新状态。
        latest = await conversation_repo.get_summary_state(db, conversation_id)
        logger.info(
            "run %s 的摘要水位写回被并发更新覆盖（new_upto=%s），保留更高水位",
            run_id,
            new_upto,
        )
        if latest is not None:
            return latest
        return summary, upto_id
    return new_summary, new_upto


__all__ = [
    "SUMMARY_SYSTEM_PROMPT",
    "build_summary_agent",
    "compact_if_needed",
    "split_for_compaction",
]
