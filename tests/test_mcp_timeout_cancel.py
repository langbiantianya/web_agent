"""MCP 请求的取消要传回远端（I7）。

``McpConnection._serve`` 给每个请求单起一个 task，与调用方**脱钩**：调用方
超时/取消后，那个 task 仍会跑完，远端副作用照常发生。这里钉住修复后的行为：
调用方放弃等待时，请求 task 会被取消（取消沿 SDK 变成 ``notifications/cancelled``）。
"""

from __future__ import annotations

import asyncio

import pytest

from app.core.mcp.manager import McpConnection


class _Server:
    """`McpConnection` 只用到 ``code`` 与 ``timeout_sec`` 等字段。"""

    def __init__(self, code: str = "srv") -> None:
        """记住 code。"""
        self.code = code
        self.tenant_id = "default"
        self.timeout_sec = 30


def _connection() -> McpConnection:
    """造一条不真的连远端的连接（队列与就绪事件手工置好）。"""
    conn = McpConnection(_Server())
    conn._queue = asyncio.Queue()  # noqa: SLF001
    conn._ready = asyncio.Event()  # noqa: SLF001
    conn._ready.set()  # noqa: SLF001
    conn._error = None  # noqa: SLF001
    conn._task = asyncio.current_task()  # noqa: SLF001 - 让 ensure() 不再起连接任务
    return conn


async def test_caller_cancellation_cancels_the_remote_request(monkeypatch):
    """调用方取消等待 → 请求 task 被判取消，而不是在后台跑完。"""
    conn = _connection()
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def _slow_dispatch(session, request):
        """模拟一个挂住的远端调用。"""
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(conn, "_dispatch", _slow_dispatch)
    serve = asyncio.create_task(conn._serve(object()))
    try:
        call = asyncio.create_task(conn._request_once("call_tool", tool="t"))
        await asyncio.wait_for(started.wait(), timeout=5)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        await asyncio.wait_for(cancelled.wait(), timeout=5)
    finally:
        conn._queue.put_nowait(None)  # noqa: SLF001 - 停掉 _serve
        await asyncio.wait({serve}, timeout=5)
        if not serve.done():
            serve.cancel()


async def test_remote_request_can_finish_normally_without_cancellation(monkeypatch):
    """正常路径不受影响：结果仍经 future 回填。"""

    async def _fast_dispatch(session, request):
        """立刻返回结果。"""
        return {"ok": True}

    conn = _connection()
    monkeypatch.setattr(conn, "_dispatch", _fast_dispatch)
    serve = asyncio.create_task(conn._serve(object()))
    try:
        assert await asyncio.wait_for(
            conn._request_once("call_tool", tool="t"), timeout=5
        ) == {"ok": True}
    finally:
        conn._queue.put_nowait(None)  # noqa: SLF001
        await asyncio.wait({serve}, timeout=5)
