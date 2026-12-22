"""V4.13 运行时上下文：时间感知、工具准则、指令不被裁剪。

运行时上下文是把「模型不知道现在几点」这件事补上的一层；裁剪修复是把
「上下文一紧、技能与 JSON 契约就被裁掉」这个漏洞堵上。两者都是单元级可验证的，
假 LLM 收到的请求体在 tests/test_skill_injection.py 里断言。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.core.agent_context import (
    build_agent_runtime_context,
    build_runtime_context_messages,
    format_moment,
    runtime_context_text,
)
from app.core.agent_runner import AgentRunner
from app.core.run_hub import RunHub
from app.models.agent import Agent

_FIXED = datetime(2026, 12, 22, 20, 35, tzinfo=timezone(timedelta(hours=8)))


def _agent(**extra) -> Agent:
    """一个最小的 Agent ORM 实例（不入库）。"""
    fields = dict(
        code="ctx",
        name="ctx",
        system_prompt="你是助手",
        model="m",
        base_url="http://x",
        api_key_cipher="x",
    )
    fields.update(extra)
    return Agent(**fields)


# ---------------------------------------------------------------- 时间与文案


def test_format_moment_writes_weekday_and_timezone():
    """时间要带星期与时区——模型默认以为自己在 UTC。"""
    assert format_moment(_FIXED) == "2026-12-22 20:35（星期二，UTC+08:00）"


def test_runtime_context_carries_time_and_cutoff_reminder():
    """正文：当前时间 + 知识截止提醒；没工具时不带工具准则。"""
    text = runtime_context_text(_FIXED)
    assert "【运行时上下文】" in text
    assert "2026-12-22 20:35" in text
    assert "星期二" in text
    assert "训练知识有截止时间" in text
    assert "【工具使用】" not in text


def test_runtime_context_adds_tool_guidance_only_when_tools_are_available():
    """有可用工具时才多一段「工具使用」准则。"""
    text = runtime_context_text(_FIXED, has_tools=True)
    assert "【工具使用】" in text
    assert "并行" in text
    assert "不要凭空编造" in text


def test_runtime_context_message_is_a_single_system_message():
    """独立成条的 system 消息（与技能正文同一条规矩）。"""
    messages = build_runtime_context_messages()
    assert len(messages) == 1
    assert messages[0]["role"] == "system"
    assert messages[0]["content"].startswith("【运行时上下文】")


def test_agent_runtime_context_follows_tool_policy():
    """“有没有工具”按**实际展开给模型**的那份算：被 tool_policy 全禁用时别教它用工具。"""
    enabled = build_agent_runtime_context(_agent(tools=["calc"]))
    assert "【工具使用】" in enabled[0]["content"]

    disabled = build_agent_runtime_context(
        _agent(tools=["calc"], tool_policy={"calc": {"enabled": False}})
    )
    assert "【工具使用】" not in disabled[0]["content"]

    plain = build_agent_runtime_context(_agent())
    assert "【工具使用】" not in plain[0]["content"]


# ------------------------------------------------------ 上下文裁剪：指令不裁


def _runner() -> AgentRunner:
    return AgentRunner(agent=_agent(), node_id="n1", run_id=1, hub=RunHub())


def test_trim_keeps_every_system_instruction_and_drops_old_history(monkeypatch):
    """超预算时先裁历史，**不裁**任何一条 system 指令（V4.13）。

    旧行为只保 turns[0]（system_prompt），技能正文、运行时上下文与 JSON 输出
    契约会在预算紧时被当成普通历史从头裁掉。
    """
    from app.config.settings import settings

    messages = [
        {"role": "system", "content": "你是助手"},
        {"role": "system", "content": "技能正文：先读 metrics 再下结论。"},
        {"role": "system", "content": "【运行时上下文】\n当前时间：2026-12-22 20:35。"},
        {"role": "system", "content": "【输出格式】必须输出 JSON。"},
        {"role": "user", "content": "很久以前的问题" * 20},
        {"role": "assistant", "content": "很久以前的回答" * 20},
        {"role": "user", "content": "现在的问题"},
    ]
    # 预算装得下 4 条 system 指令 + 最后一条用户输入，装不下旧历史
    monkeypatch.setattr(settings, "context_max_tokens", 120)

    trimmed = _runner()._trim_to_budget(messages)
    contents = [m["content"] for m in trimmed]

    assert contents[:4] == [m["content"] for m in messages[:4]]
    assert contents[-1] == "现在的问题"
    assert all("很久以前" not in c for c in contents)
    assert [m["role"] for m in trimmed[:4]] == ["system"] * 4


def test_trim_still_keeps_latest_turn_when_system_alone_exceeds_budget(monkeypatch):
    """指令本身就超预算时：指令照例全保，且至少留下最后一轮（当前输入）。"""
    from app.config.settings import settings

    messages = [
        {"role": "system", "content": "你是助手"},
        {"role": "system", "content": "技能正文：先读 metrics 再下结论。"},
        {"role": "user", "content": "很久以前的问题" * 20},
        {"role": "user", "content": "现在的问题"},
    ]
    monkeypatch.setattr(settings, "context_max_tokens", 5)

    trimmed = _runner()._trim_to_budget(messages)
    contents = [m["content"] for m in trimmed]
    assert contents[:2] == [messages[0]["content"], messages[1]["content"]]
    assert contents[-1] == "现在的问题"