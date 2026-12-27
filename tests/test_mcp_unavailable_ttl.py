"""I8：MCP「不可用」标记带 TTL，巡检任务会重探。

设计审查报告 I8 指出：一次连接失败就把服务器永久标成不可用 → 工具不展开
给模型 → 模型看不见就不调 → 永不触发重连 → 一直不可用。这里验证：

1. 标记在 ``mcp_unavailable_ttl_sec`` 到期后自动失效（工具重新展开）；
2. 巡检任务周期调用 :meth:`McpClientManager.reprobe_unavailable`，连上就清标记；
3. 重探仍失败就续期，删掉/禁用的服务器直接清标记。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.config.settings import settings
from app.core.mcp.manager import McpClientManager
from app.repo.mcp_repo import mcp_server_repo


@pytest.mark.asyncio
async def test_unavailable_marker_expires_after_ttl(monkeypatch):
    """TTL 到期后 is_available 恢复为 True，原因也不再报。"""
    manager = McpClientManager()
    monkeypatch.setattr(settings, "mcp_unavailable_ttl_sec", 0.05)

    manager.mark_unavailable("srv", "连接超时")
    assert manager.is_available("srv") is False
    assert manager.unavailable_reason("srv") == "连接超时"

    await asyncio.sleep(0.08)
    assert manager.is_available("srv") is True
    assert manager.unavailable_reason("srv") is None


@pytest.mark.asyncio
async def test_reprobe_recovers_server_when_connection_works(monkeypatch):
    """巡检重探成功 → 清掉不可用标记。"""
    manager = McpClientManager()
    monkeypatch.setattr(settings, "mcp_unavailable_ttl_sec", 0.0)
    server = SimpleNamespace(code="srv", enabled=1)
    probed: list[object] = []

    async def _fake_get_by_code(db, code, tenant_id=None):  # noqa: ARG001
        assert code == "srv"
        return server

    async def _fake_list_tools(target):
        probed.append(target)
        return []

    monkeypatch.setattr(mcp_server_repo, "get_by_code", _fake_get_by_code)
    monkeypatch.setattr(manager, "list_tools", _fake_list_tools)

    manager.mark_unavailable("srv", "一次网络抖动")
    recovered = await manager.reprobe_unavailable()

    assert recovered == 1
    assert probed == [server]
    assert manager.is_available("srv") is True
    assert manager.unavailable_reason("srv") is None


@pytest.mark.asyncio
async def test_reprobe_renews_ttl_when_still_failing(monkeypatch):
    """重探仍连不上 → 续期（新的 TTL 内仍不可用），原因更新为最新错误。"""
    manager = McpClientManager()
    monkeypatch.setattr(settings, "mcp_unavailable_ttl_sec", 0.0)
    server = SimpleNamespace(code="srv", enabled=1)

    async def _fake_get_by_code(db, code, tenant_id=None):  # noqa: ARG001
        return server

    async def _failing_list_tools(_target):
        raise RuntimeError("还是连不上")

    monkeypatch.setattr(mcp_server_repo, "get_by_code", _fake_get_by_code)
    monkeypatch.setattr(manager, "list_tools", _failing_list_tools)

    manager.mark_unavailable("srv", "第一次失败")
    # 之后的续期按正常 TTL 记，方便断言「续期后仍不可用」。
    monkeypatch.setattr(settings, "mcp_unavailable_ttl_sec", 60.0)
    recovered = await manager.reprobe_unavailable()

    assert recovered == 0
    assert manager.is_available("srv") is False
    assert "还是连不上" in (manager.unavailable_reason("srv") or "")


@pytest.mark.asyncio
async def test_reprobe_clears_marker_for_missing_server(monkeypatch):
    """服务器已被删 / 禁用 → 标记直接清掉，不留在表里。"""
    manager = McpClientManager()
    monkeypatch.setattr(settings, "mcp_unavailable_ttl_sec", 0.0)

    async def _fake_get_by_code(db, code, tenant_id=None):  # noqa: ARG001
        return None

    monkeypatch.setattr(mcp_server_repo, "get_by_code", _fake_get_by_code)

    manager.mark_unavailable("gone", "连不上")
    assert await manager.reprobe_unavailable() == 0
    assert manager.is_available("gone") is True
    assert manager.unavailable_reason("gone") is None


@pytest.mark.asyncio
async def test_idle_reaper_also_reprobes_unavailable(monkeypatch):
    """巡检循环除了回收空闲连接，也调用重探。"""
    manager = McpClientManager()
    monkeypatch.setattr(settings, "mcp_idle_sweep_interval_sec", 0.01)
    calls = {"close_idle": 0, "reprobe": 0}

    async def _close_idle():
        calls["close_idle"] += 1
        return 0

    async def _reprobe():
        calls["reprobe"] += 1
        return 0

    monkeypatch.setattr(manager, "close_idle", _close_idle)
    monkeypatch.setattr(manager, "reprobe_unavailable", _reprobe)

    manager.start_idle_reaper()
    try:
        # start_idle_reaper 把间隔下限钉在 0.1 秒，等足够跑一轮。
        await asyncio.sleep(0.25)
    finally:
        await manager.stop_idle_reaper()

    assert calls["close_idle"] >= 1
    assert calls["reprobe"] >= 1
