"""工具级白名单、并发闸门与超时。"""

from __future__ import annotations

import asyncio
import time
from uuid import uuid4

import httpx
import pytest

import app.core.agent_runner as runner_mod
from app.core.agent_runner import AgentRunner
from tests.conftest import admin_api_app, authenticate_admin
from app.models.agent import Agent


class _Runner(AgentRunner):
    """隔离事件出口的测试 Runner。"""

    async def _emit(self, event_type, payload):
        """丢弃测试事件，只验证工具执行路径。"""
        return None


def _agent(concurrency: int = 4, timeout_sec: float = 1.0) -> Agent:
    """构造带 calc 工具策略的内存 Agent。"""
    return Agent(
        code=f"policy-{uuid4().hex[:8]}",
        name="policy",
        system_prompt="test",
        model="fake",
        base_url="http://invalid.test/v1",
        api_key_cipher="x",
        tools=["calc"],
        tool_policy={
            "calc": {
                "enabled": True,
                "max_concurrency": concurrency,
                "timeout_sec": timeout_sec,
            }
        },
    )


def _call(index: int) -> dict:
    """构造一个合法形态的 tool_call。"""
    return {
        "id": f"call-{index}",
        "type": "function",
        "function": {
            "name": "calc",
            "arguments": '{"expression":"1+1"}',
        },
    }


@pytest.mark.asyncio
async def test_disabled_tool_is_not_exposed_or_allowed():
    """enabled=false 同时收紧模型 schema 与服务端执行白名单。"""
    agent = _agent()
    agent.tool_policy["calc"]["enabled"] = False
    runner = _Runner(agent=agent, node_id="n", run_id=1, hub=None)
    assert runner._allowed_tools() == []


@pytest.mark.asyncio
async def test_same_tool_calls_run_concurrently_up_to_policy(monkeypatch):
    """同一轮的多个调用并行执行，同名工具受各自信号量限制。"""
    async def _slow(*_args, **_kwargs):
        """模拟耗时工具调用。"""
        await asyncio.sleep(0.08)
        return True, "ok"

    async def _no_audit(**_kwargs):
        """跳过节流测试中的审计写入。"""
        return None

    monkeypatch.setattr(runner_mod, "execute_tool", _slow)
    monkeypatch.setattr(runner_mod, "record_tool_audit", _no_audit)
    runner = _Runner(
        agent=_agent(concurrency=2),
        node_id="n",
        run_id=1,
        hub=None,
    )
    started = time.monotonic()
    outcomes = await asyncio.gather(
        runner._execute_one_tool_call(_call(1)),
        runner._execute_one_tool_call(_call(2)),
    )
    elapsed = time.monotonic() - started
    assert [item[2] for item in outcomes] == [True, True]
    assert elapsed < 0.15


@pytest.mark.asyncio
async def test_same_tool_concurrency_one_serializes(monkeypatch):
    """max_concurrency=1 时同名调用必须串行。"""
    async def _slow(*_args, **_kwargs):
        """模拟耗时工具调用。"""
        await asyncio.sleep(0.06)
        return True, "ok"

    async def _no_audit(**_kwargs):
        """跳过节流测试中的审计写入。"""
        return None

    monkeypatch.setattr(runner_mod, "execute_tool", _slow)
    monkeypatch.setattr(runner_mod, "record_tool_audit", _no_audit)
    runner = _Runner(
        agent=_agent(concurrency=1),
        node_id="n",
        run_id=1,
        hub=None,
    )
    started = time.monotonic()
    await asyncio.gather(
        runner._execute_one_tool_call(_call(1)),
        runner._execute_one_tool_call(_call(2)),
    )
    assert time.monotonic() - started >= 0.11


@pytest.mark.asyncio
async def test_tool_timeout_is_fed_back_not_fatal(monkeypatch):
    """超时转成工具失败结果，模型可自行改路。"""
    async def _hang(*_args, **_kwargs):
        """模拟超过策略时限的工具调用。"""
        await asyncio.sleep(0.2)
        return True, "late"

    audited = []

    async def _capture(**kwargs):
        """捕获超时审计载荷供断言。"""
        audited.append(kwargs)
        return None

    monkeypatch.setattr(runner_mod, "execute_tool", _hang)
    monkeypatch.setattr(runner_mod, "record_tool_audit", _capture)
    runner = _Runner(
        agent=_agent(timeout_sec=0.03),
        node_id="n",
        run_id=1,
        hub=None,
    )
    _, _, ok, output = await runner._execute_one_tool_call(_call(1))
    assert ok is False
    assert "执行超过" in output
    assert audited and audited[0]["failure_type"] == "timeout"


# ------------------------------------------------------------------ 并发闸门（I1）


@pytest.mark.asyncio
async def test_tool_concurrency_gate_is_process_wide_across_runners(monkeypatch):
    """不同节点（不同 Runner）调同名工具，共享同一个并发上限。

    Runner 是「一次节点执行」的生命周期（编排器每个节点新建一个）——闸门建在
    Runner 里的话，两条并行分支的实际并发就是配置值 × 2。
    """
    from app.core import tool_gates

    tool_gates.reset_gates()
    active = 0
    peak = 0

    async def _slow(*_args, **_kwargs):
        """记录同时在跑的峰值。"""
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.06)
        active -= 1
        return True, "ok"

    async def _no_audit(**_kwargs):
        """跳过节流测试中的审计写入。"""
        return None

    monkeypatch.setattr(runner_mod, "execute_tool", _slow)
    monkeypatch.setattr(runner_mod, "record_tool_audit", _no_audit)
    # 两个 Runner = 同名工具、两个「节点」。
    first = _Runner(agent=_agent(concurrency=1), node_id="n1", run_id=1, hub=None)
    second = _Runner(agent=_agent(concurrency=1), node_id="n2", run_id=1, hub=None)
    started = time.monotonic()
    await asyncio.gather(
        first._execute_one_tool_call(_call(1)),
        second._execute_one_tool_call(_call(2)),
    )
    elapsed = time.monotonic() - started
    assert peak == 1, f"跨 Runner 的并发峰值应为 1，实际 {peak}"
    assert elapsed >= 0.11, f"两次调用应串行，实际 {elapsed:.3f}s"


@pytest.mark.asyncio
async def test_tool_concurrency_gate_is_shared_across_agents(monkeypatch):
    """不同 Agent 的同名工具共享同一闸门：单值键 tool_name 下必须串行。"""
    from app.core import tool_gates

    tool_gates.reset_gates()
    active = 0
    peak = 0

    async def _slow(*_args, **_kwargs):
        """记录同时在跑的峰值。"""
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.08)
        active -= 1
        return True, "ok"

    async def _no_audit(**_kwargs):
        """跳过节流测试中的审计写入。"""
        return None

    monkeypatch.setattr(runner_mod, "execute_tool", _slow)
    monkeypatch.setattr(runner_mod, "record_tool_audit", _no_audit)
    agent_a = _agent(concurrency=1)
    agent_b = _agent(concurrency=1)
    runner_a = _Runner(agent=agent_a, node_id="n", run_id=1, hub=None)
    runner_b = _Runner(agent=agent_b, node_id="n", run_id=2, hub=None)
    started = time.monotonic()
    await asyncio.gather(
        runner_a._execute_one_tool_call(_call(1)),
        runner_b._execute_one_tool_call(_call(2)),
    )
    elapsed = time.monotonic() - started
    assert peak == 1, f"不同 Agent 的同名工具应共享闸门，实际峰值 {peak}"
    assert elapsed >= 0.11, f"两次调用应串行，实际 {elapsed:.3f}s"


@pytest.mark.asyncio
async def test_tool_timeout_cancels_the_tool_task(monkeypatch):
    """超时不只是「不等了」：本地执行任务要被取消（I7）。"""
    cancelled = asyncio.Event()

    async def _hang(*_args, **_kwargs):
        """挂住直到被取消。"""
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return True, "late"

    async def _no_audit(**_kwargs):
        """跳过审计写入。"""
        return None

    monkeypatch.setattr(runner_mod, "execute_tool", _hang)
    monkeypatch.setattr(runner_mod, "record_tool_audit", _no_audit)
    runner = _Runner(
        agent=_agent(timeout_sec=0.03), node_id="n", run_id=1, hub=None
    )
    _, _, ok, output = await runner._execute_one_tool_call(_call(1))
    assert ok is False
    assert cancelled.is_set(), "超时后工具任务应被取消"
    # 文案不能承诺「已中止」——取消是尽力而为，远端可能还在跑。
    assert "已放弃等待" in output
    assert "已中止" not in output


@pytest.mark.asyncio
async def test_agent_api_validates_tool_policy():
    """保存期拒绝未授权工具策略，接受合法策略。"""
    app = admin_api_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", timeout=30
        ) as client:
            await authenticate_admin(client)
            code = f"policy-{uuid4().hex[:8]}"
            invalid = await client.post(
                "/api/agents",
                json={
                    "code": code,
                    "name": "p",
                    "system_prompt": "x",
                    "model": "m",
                    "base_url": "http://x",
                    "tools": ["calc"],
                    "tool_policy": {
                        "now": {"enabled": True},
                    },
                },
            )
            assert invalid.status_code == 400

            valid = await client.post(
                "/api/agents",
                json={
                    "code": code,
                    "name": "p",
                    "system_prompt": "x",
                    "model": "m",
                    "base_url": "http://x",
                    "tools": ["calc"],
                    "tool_policy": {
                        "calc": {
                            "enabled": False,
                            "max_concurrency": 2,
                            "timeout_sec": 3,
                        }
                    },
                },
            )
            assert valid.status_code == 201, valid.text
            assert valid.json()["tool_policy"]["calc"]["enabled"] is False


