"""工具并发的**进程级**闸门（I1）。

## 为什么必须是进程级

``AgentRunner`` 是「一次节点执行」的生命周期——编排器每个节点都新建一个
Runner（``orchestrator.py`` 的 ``_run_node``）。把信号量建在 Runner 里，实际
并发上限就是「配置值 × 并行分支数 × 进程数」：同一个 workflow 的三条并行分支
各起一个 Runner，配 ``max_concurrency=1`` 也拦不住跨分支并发。

``app/core/README.md`` 写下的口径本来就是「同名工具并发」——全局的。所以闸门
放在进程级注册表里，按 ``(tenant_id, tool_name)`` 索引：同一租户的同名工具在
所有 run、所有并行分支之间共享同一个上限；不同租户互不影响。

## 为什么不用 asyncio.Semaphore

策略里的 ``max_concurrency`` 是**运行时可改**的配置（管理端改 Agent 的
``tool_policy``），而 ``Semaphore`` 的额度建出来之后只有「加」没有「减」。
这里用计数 + 等待队列，额度变化在下一次 ``acquire`` 时立刻生效：已经在跑的
调用不会被打断，只是新的调用要等活跃数降到新额度以下。

## 等待队列自己管，释放是同步的

``release()`` 故意不做成协程：调用方在 ``finally`` 里释放，而在取消路径上
``finally`` 里再 ``await`` 一个锁是非法的（如果主体正在被取消，那个锁上的等待
会立刻再吃一次 ``CancelledError``）。所以这里用显式等待队列而不是
``asyncio.Condition``——asyncio 本身也是单线程协作式调度，检查与修改之间
没有 ``await``，不存在竞态。
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.core.tool_policy import DEFAULT_MAX_CONCURRENCY

logger = logging.getLogger(__name__)


class ToolGate:
    """一个 ``(tenant_id, tool_name)`` 的进程级并发闸门。"""

    def __init__(self, limit: int = DEFAULT_MAX_CONCURRENCY) -> None:
        """按初始额度建闸门。

        Args:
            limit: 初始并发上限（第一次 ``acquire`` 时会按策略覆盖）。
        """
        self._limit = max(1, limit)
        self._active = 0
        self._waiters: deque[asyncio.Future[None]] = deque()

    @property
    def limit(self) -> int:
        """当前额度。"""
        return self._limit

    @property
    def active(self) -> int:
        """当前占用名额的调用数。"""
        return self._active

    @property
    def waiting(self) -> int:
        """当前在排队的调用数。"""
        return len(self._waiters)

    async def acquire(self, limit: int) -> None:
        """拿一个名额；并发已满时排队等待。

        Args:
            limit: 策略要求的并发上限。与当前额度不同时立即调整（立刻生效）。
        """
        if limit != self._limit:
            self._limit = max(1, limit)
            self._wake_waiters()
        if self._active < self._limit:
            self._active += 1
            return
        waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append(waiter)
        try:
            await waiter
        except asyncio.CancelledError:
            if waiter.done() and not waiter.cancelled():
                # 名额已经分给我了、调用方却放弃了：还给下一个等待者。
                self.release()
            else:
                waiter.cancel()
                try:
                    self._waiters.remove(waiter)
                except ValueError:  # pragma: no cover - 已经被 _wake_waiters 取走
                    pass
            raise

    def release(self) -> None:
        """还一个名额并唤醒等待者。"""
        if self._active > 0:
            self._active -= 1
        self._wake_waiters()

    def _wake_waiters(self) -> None:
        """按当前额度把排队的调用唤醒（保持 FIFO）。"""
        while self._waiters and self._active < self._limit:
            waiter = self._waiters.popleft()
            if waiter.done():
                continue
            self._active += 1
            waiter.set_result(None)

    @asynccontextmanager
    async def slot(self, limit: int) -> AsyncIterator[None]:
        """占一个名额的上下文管理器。

        Args:
            limit: 策略要求的并发上限。

        Yields:
            ``None``——进入时已拿到名额，退出时释放。
        """
        await self.acquire(limit)
        try:
            yield
        finally:
            self.release()


#: 进程级注册表：``(tenant_id, tool_name) -> ToolGate``。
#: 条目数被「租户数 × 工具数」封顶（每个工具名都是注册表里的固定名字或 MCP
#: 限定名），不会随 run 数增长。
_GATES: dict[tuple[str, str], ToolGate] = {}


def gate_for(tenant_id: str | None, tool_name: str) -> ToolGate:
    """取（或建）某个租户、某个工具名的进程级闸门。

    Args:
        tenant_id: 租户；空串 / ``None`` 归到 ``default``。
        tool_name: 工具名（内置名或 MCP 限定名）。

    Returns:
        进程内唯一的 :class:`ToolGate`。
    """
    key = ((tenant_id or "default"), tool_name)
    gate = _GATES.get(key)
    if gate is None:
        gate = ToolGate()
        _GATES[key] = gate
    return gate


def reset_gates() -> None:
    """清空注册表（测试用；生产进程不需要调用）。"""
    _GATES.clear()
