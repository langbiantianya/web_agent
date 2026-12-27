"""conversation 增加 active_run_id：原子化的「会话同一时间只允许一个 run」守卫（审查 M1）。

Revision ID: c3f7a9b2d4e6
Revises: b7c4d1e9a3f2
Create Date: 2026-12-27

原来的守卫是「锁会话行（SQLite 上 ``FOR UPDATE`` 是空操作）+ 查进行中 run →
建 run」。它既依赖行锁（SQLite 没有），又依赖可重复读快照能看到并发请求刚提交
的 run（请求级会话在读之前已经查过库，快照更早）。

新方案是单条条件更新：``UPDATE conversation SET active_run_id = :run_id
WHERE id = :id AND active_run_id IS NULL``。``rowcount`` 为 1 才算抢到；抢不到
就是 409。跨 SQLite / MySQL / PostgreSQL 语义一致。run 到终态时由
``run_repo.finish`` 在同一事务里把 ``active_run_id`` 清空。

存量数据：升级时把「当前确有进行中 run」的会话回填成那条 run 的 id（若有
多条则取最小 id），避免滚动升级期间正在跑的 run 被新请求绕过。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "c3f7a9b2d4e6"
down_revision = "b7c4d1e9a3f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """给 conversation 加活跃 run 占位列并回填存量。"""
    with op.batch_alter_table("conversation") as batch:
        batch.add_column(sa.Column("active_run_id", sa.BigInteger(), nullable=True))
        batch.create_index("idx_conversation_active_run", ["active_run_id"])
    op.execute(
        "UPDATE conversation SET active_run_id = ("
        "SELECT MIN(r.id) FROM run r "
        "WHERE r.conversation_id = conversation.id "
        "AND r.status IN ('pending', 'running', 'waiting')"
        ")"
    )


def downgrade() -> None:
    """移除活跃 run 占位列。"""
    with op.batch_alter_table("conversation") as batch:
        batch.drop_index("idx_conversation_active_run")
        batch.drop_column("active_run_id")
