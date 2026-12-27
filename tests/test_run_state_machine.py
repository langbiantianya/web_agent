"""run 状态机的终态守卫（S3）。

改 run 状态的有三条路径：编排器收尾、用户取消、审批超时恢复。它们互不知情，
过去都没有前置校验，于是先到的那条会被后到的抹掉——最典型的就是：用户在审批
等待期间点了「停止」，稍后审批到期，巡检把**已被取消**的 run 复活成 running，
继续烧 token。

这里钉死：

1. 终态不可覆盖（``mark_running`` / ``finish`` / ``pause`` 都带前置条件）；
2. 取消与超时恢复互相校验——run 不在等人审批时，超时巡检不收口、不恢复；
3. 取消停在审批节点上的 run 时，那条待审批记录一起作废。
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.config.db import SessionLocal
from app.core.approval_timeout import expire_due_approvals
from app.models.base import utcnow
from app.models.enums import RunStatus
from app.models.run import Run
from app.repo.run_approval_repo import run_approval_repo
from app.repo.run_repo import run_repo


async def _make_run(status: str, *, run_id: int = 9_000_001) -> int:
    """建一条指定状态的 run。"""
    async with SessionLocal() as db:
        db.add(
            Run(
                id=run_id,
                conversation_id=1,
                workflow_id=1,
                status=status,
                last_seq=7,
            )
        )
        await db.commit()
    return run_id


async def _status_of(run_id: int) -> str:
    """读回 run 的状态。"""
    async with SessionLocal() as db:
        run = await run_repo.get_by_id(db, run_id)
        assert run is not None
        return run.status


@pytest.mark.asyncio
async def test_mark_running_does_not_revive_a_cancelled_run():
    """已取消的 run 不许被拉回 running。"""
    run_id = await _make_run(RunStatus.CANCELLED.value, run_id=9_000_001)
    async with SessionLocal() as db:
        assert await run_repo.mark_running(db, run_id) is False
    assert await _status_of(run_id) == RunStatus.CANCELLED.value


@pytest.mark.asyncio
async def test_mark_running_moves_pending_and_waiting_runs():
    """pending / waiting 的 run 照常推得动（守卫不能把正常路径堵死）。"""
    for offset, status in enumerate(
        (RunStatus.PENDING.value, RunStatus.WAITING.value)
    ):
        run_id = await _make_run(status, run_id=9_000_010 + offset)
        async with SessionLocal() as db:
            assert await run_repo.mark_running(db, run_id) is True
        assert await _status_of(run_id) == RunStatus.RUNNING.value


@pytest.mark.asyncio
async def test_finish_does_not_overwrite_a_terminal_run():
    """终态不被后来的收尾覆盖。"""
    run_id = await _make_run(RunStatus.CANCELLED.value, run_id=9_000_020)
    async with SessionLocal() as db:
        assert (
            await run_repo.finish(db, run_id, RunStatus.DONE, 99, "迟到的收尾")
            is False
        )
    assert await _status_of(run_id) == RunStatus.CANCELLED.value


@pytest.mark.asyncio
async def test_pause_does_not_revive_a_terminal_run():
    """终态的 run 不许被拉回 waiting。"""
    run_id = await _make_run(RunStatus.CANCELLED.value, run_id=9_000_030)
    async with SessionLocal() as db:
        assert await run_repo.pause(db, run_id, 3, "gate") is False
    assert await _status_of(run_id) == RunStatus.CANCELLED.value


@pytest.mark.asyncio
async def test_timeout_scan_skips_runs_that_are_no_longer_waiting(monkeypatch):
    """run 已不在等人审批时，超时巡检不收口、不恢复。"""
    from app.core import approval_timeout

    run_id = await _make_run(RunStatus.CANCELLED.value, run_id=9_000_040)
    async with SessionLocal() as db:
        approval = await run_approval_repo.create(
            db,
            run_id,
            "gate",
            "请审批",
            deadline_at=utcnow() - timedelta(seconds=1),
        )
        approval_id = approval.id

    resumed: list[int] = []

    class _FakeOrchestrator:
        """记录恢复调用的假编排器。"""

        def spawn_resume(self, target: int, decision: dict) -> None:
            """记下被拉起的 run。"""
            resumed.append(target)

    monkeypatch.setattr(
        approval_timeout, "get_orchestrator", lambda: _FakeOrchestrator(), raising=False
    )
    monkeypatch.setattr(
        "app.core.orchestrator.get_orchestrator", lambda: _FakeOrchestrator()
    )

    finalized = await expire_due_approvals()

    assert finalized == 0
    assert resumed == []
    async with SessionLocal() as db:
        row = await run_approval_repo.get_by_id(db, approval_id)
        assert row is not None
        assert row.status == "pending"
    assert await _status_of(run_id) == RunStatus.CANCELLED.value


@pytest.mark.asyncio
async def test_timeout_scan_still_resumes_waiting_runs(monkeypatch):
    """正常路径不受影响：run 还在等人审批时，超时巡检照旧收口并恢复。"""
    from app.core import approval_timeout

    run_id = await _make_run(RunStatus.WAITING.value, run_id=9_000_050)
    async with SessionLocal() as db:
        approval = await run_approval_repo.create(
            db,
            run_id,
            "gate",
            "请审批",
            deadline_at=utcnow() - timedelta(seconds=1),
        )
        approval_id = approval.id

    resumed: list[int] = []

    class _FakeOrchestrator:
        """记录恢复调用的假编排器。"""

        def spawn_resume(self, target: int, decision: dict) -> None:
            """记下被拉起的 run。"""
            resumed.append(target)

    monkeypatch.setattr(
        "app.core.orchestrator.get_orchestrator", lambda: _FakeOrchestrator()
    )

    finalized = await expire_due_approvals()

    assert finalized == 1
    assert resumed == [run_id]
    async with SessionLocal() as db:
        row = await run_approval_repo.get_by_id(db, approval_id)
        assert row is not None
        assert row.status == "rejected"
        assert row.decided_by == "system:timeout"


@pytest.mark.asyncio
async def test_cancelling_a_waiting_run_voids_the_pending_approval():
    """取消停在审批节点上的 run 时，待审批记录一起作废。"""
    run_id = await _make_run(RunStatus.WAITING.value, run_id=9_000_060)
    async with SessionLocal() as db:
        approval = await run_approval_repo.create(
            db, run_id, "gate", "请审批", deadline_at=None
        )
        approval_id = approval.id
        assert await run_approval_repo.cancel_pending(db, run_id) == 1

    # 新会话回读：同会话里已缓存的 ORM 对象不会被 Core UPDATE 刷新。
    async with SessionLocal() as db:
        row = await run_approval_repo.get_by_id(db, approval_id)
        assert row is not None
        assert row.status == "rejected"
        assert row.decided_by == "system:cancel"

        # 已经作废的审批不会再被作废一次。
        assert await run_approval_repo.cancel_pending(db, run_id) == 0
