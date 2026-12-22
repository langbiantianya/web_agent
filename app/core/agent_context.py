"""Agent 运行时上下文：让模型知道「现在」和「手上有哪些工具」（V4.13）。

## 这一层补的是什么

模型的权重停在训练截止日，而 Agent 的 ``system_prompt`` 是运营手写的静态文本；
配了工具，却没有一句话告诉模型「该用、可并行、别编」。两者叠加的后果是：
用户问「今天几号」「最近有什么新规」时，模型只能拿训练语料里离得最近
的那条去答——**它不知道自己活在什么时候**。

因此每个节点在**组装 messages 的那一刻**追加一条独立的 system 消息：

- 当前时间（含星期与时区）：节点执行时现取，不是构建期、也不是进程启动期；
- 知识截止提醒：涉及时效性信息时先用工具核实，核实不了就如实说明；
- 工具使用准则：只在 Agent 真的配了可用工具时出现。

## 两条不变式

1. **独立成条，不改 system_prompt**：与技能正文同一条规矩（§22.6）。运营在后台
   「系统提示词」里看到的就是模型收到的第一段 system 消息，不能被偷偷注水；
2. **预览与运行时逐字一致**：编排器与「生效提示词预览」都走
   :func:`build_agent_runtime_context`，不允许两处各写一份文案。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.tool_policy import enabled_tool_names
from app.core.tools import known_tool_names

_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def _tz_label(offset) -> str:
    """把 UTC 偏移量写成 ``UTC+08:00`` 的样子。"""
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    hours, rest = divmod(total, 3600)
    return f"UTC{sign}{hours:02d}:{rest // 60:02d}"


def format_moment(now: datetime) -> str:
    """把一刻时钟写成 ``2026-12-22 20:35（星期二，UTC+08:00）``。

    时区必须写出来：模型默认以为「现在」是 UTC，光给日期时间会差出一整天。
    带时区的 ``now`` 按它自己的时区写（不换算成机器本地时区）——单测
    因此能给固定时刻，不看运行机器的时区。
    """
    local = now if now.tzinfo is not None else now.astimezone()
    offset = local.utcoffset()
    tz = _tz_label(offset) if offset is not None else "本地时区"
    return f"{local.strftime('%Y-%m-%d %H:%M')}（{_WEEKDAYS[local.weekday()]}，{tz}）"


def runtime_context_text(now: datetime | None = None, *, has_tools: bool = False) -> str:
    """运行时上下文的正文。

    Args:
        now: 取哪一刻的时钟；``None`` 表示现在（节点执行时刻）。
        has_tools: 该 Agent 此刻是否真的有可用工具（决定要不要带工具准则）。

    Returns:
        一段可直接作为独立 system 消息发送的中文文本。
    """
    moment = format_moment(now if now is not None else datetime.now().astimezone())
    lines = [
        "【运行时上下文】",
        f"当前时间：{moment}。",
        (
            "你的训练知识有截止时间，不代表现在。涉及「今天」「最近」「最新」这些"
            "时效性信息时，不要凭记忆作答：有能核实的工具就先用工具，没有就如实"
            "说明无法确认最新情况。"
        ),
    ]
    if has_tools:
        lines += [
            "",
            "【工具使用】",
            (
                "可调用的工具在 tools 参数里。需要事实、计算、时间或技能资料时先调用"
                "工具，不要凭空编造；互不依赖的调用可以在同一轮里并行发出；工具报错"
                "时如实说明，不要假装成功。"
            ),
        ]
    return "\n".join(lines)


def build_runtime_context_messages(
    now: datetime | None = None, *, has_tools: bool = False
) -> list[dict]:
    """把运行时上下文包成一条 ``role=system`` 的消息。"""
    return [
        {"role": "system", "content": runtime_context_text(now, has_tools=has_tools)}
    ]


def build_agent_runtime_context(agent: Any, now: datetime | None = None) -> list[dict]:
    """按 Agent 配置产出运行时上下文消息。

    编排器与「生效提示词预览」都调它——两边必须逐字一致。

    「有没有工具」按**实际会展开给模型**的那一份算（白名单 × 工具策略），
    与 ``AgentRunner`` 展开 ``tools`` 参数时的口径相同：配了工具但被 ``tool_policy`` 全禁用的
    Agent，模型看不到任何工具 schema，这里也不该告诉它「去用工具」。
    """
    names = enabled_tool_names(
        known_tool_names(getattr(agent, "tools", None)),
        getattr(agent, "tool_policy", None),
    )
    return build_runtime_context_messages(now, has_tools=bool(names))


__all__ = [
    "build_agent_runtime_context",
    "build_runtime_context_messages",
    "format_moment",
    "runtime_context_text",
]
