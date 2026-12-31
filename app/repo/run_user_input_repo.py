"""run_user_input 的仓储层：交互节点的待答与回答（V4.33）。"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.base import utcnow
from app.models.run_user_input import RunUserInput


class RunUserInputRepo:
    """交互记录的读写。"""

    async def create(
        self,
        db: AsyncSession,
        run_id: int,
        node_id: str,
        prompt: str,
        *,
        options: list[dict] | None = None,
        allow_free_text: bool = True,
    ) -> RunUserInput:
        """开一条待回答的交互记录。

        没有唯一约束：环回时同一个交互节点会被走到多次，每次都是新的一轮提问。
        """
        row = RunUserInput(
            run_id=run_id,
            node_id=node_id,
            status="pending",
            prompt=prompt,
            options_json=list(options or []),
            allow_free_text=1 if allow_free_text else 0,
            answer_value=None,
            answer_label=None,
            answered_by=None,
            answered_at=None,
        )
        db.add(row)
        await db.commit()
        return row

    async def get_by_id(self, db: AsyncSession, interaction_id: int) -> RunUserInput | None:
        """按 id 取一条交互记录。"""
        return await db.get(RunUserInput, interaction_id)

    async def get_pending(self, db: AsyncSession, run_id: int) -> RunUserInput | None:
        """取该 run 当前待回答的交互记录（同一时刻至多一条）。"""
        stmt = (
            sa.select(RunUserInput)
            .where(
                RunUserInput.run_id == run_id,
                RunUserInput.status == "pending",
            )
            .order_by(RunUserInput.id.desc())
        )
        return await db.scalar(stmt.limit(1))

    async def list_by_run(self, db: AsyncSession, run_id: int) -> list[RunUserInput]:
        """列出该 run 的全部交互记录（按发生顺序）。"""
        stmt = (
            sa.select(RunUserInput)
            .where(RunUserInput.run_id == run_id)
            .order_by(RunUserInput.id.asc())
        )
        return list(await db.scalars(stmt))

    async def answer(
        self,
        db: AsyncSession,
        interaction_id: int,
        value: str,
        label: str,
        answered_by: str | None,
    ) -> RunUserInput | None:
        """记录一条回答并返回最新记录；已被回答/作废时返回 ``None``。

        用条件更新（``WHERE status='pending'``）而不是先读后写：两个标签页同时
        点「提交」时只有一个能拿到 rowcount=1，另一个返回 ``None`` → 接口回 409，
        不会出现两次恢复同一条图。
        """
        result = await db.execute(
            sa.update(RunUserInput)
            .where(
                RunUserInput.id == interaction_id,
                RunUserInput.status == "pending",
            )
            .values(
                status="answered",
                answer_value=value,
                answer_label=label,
                answered_by=(answered_by or "").strip()[:64] or None,
                answered_at=utcnow(),
            )
        )
        await db.commit()
        if not result.rowcount:
            return None
        return await self.get_by_id(db, interaction_id)

    async def cancel_pending(self, db: AsyncSession, run_id: int) -> int:
        """作废该 run 尚未回答的交互项（用户取消了这次 run 时调用）。

        Returns:
            作废的条数。
        """
        result = await db.execute(
            sa.update(RunUserInput)
            .where(
                RunUserInput.run_id == run_id,
                RunUserInput.status == "pending",
            )
            .values(status="cancelled", answered_at=utcnow())
        )
        await db.commit()
        return int(result.rowcount or 0)


run_user_input_repo = RunUserInputRepo()