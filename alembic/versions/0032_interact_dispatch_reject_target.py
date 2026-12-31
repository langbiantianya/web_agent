"""用户交互节点与审批驳回打回：建 run_user_input，放开审批节点的唯一约束。

Revision ID: e2b7c4d91a03
Revises: d1f0a7c93b52
Create Date: 2026-12-29

V4.33 给工作流加了两种节点能力，各带一处库结构变化：

1. **interact（用户交互）节点**：挂起等人选一个选项或自己填 → 新表
   ``run_user_input`` 存待答与回答；
2. **approval 驳回打回指定节点（rejectTarget）**：同一条 run 里同一个审批节点
   会被走到多次，每次是一轮新的审批 → ``run_approval`` 上旧的
   ``uk_run_approval_node (run_id, node_id)`` 唯一约束必须去掉，换成普通索引
   ``idx_approval_run``。

多方言注意：SQLite 不支持 ``ALTER TABLE ... DROP CONSTRAINT``，所以删约束走
``batch_alter_table``（SQLite 上重建表，MySQL/PG 上是就地 DDL）。

离线渲染（``alembic upgrade head --sql``）连不上库、查不到对象是否存在，按
「全新库」出完整 DDL 供人检查（与 0031 同一口径）。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql as mysql_dialect

revision = "e2b7c4d91a03"
down_revision = "d1f0a7c93b52"
branch_labels = None
depends_on = None

DATETIME3 = sa.DateTime().with_variant(mysql_dialect.DATETIME(fsp=3), "mysql")


def _is_offline() -> bool:
    """当前是不是离线渲染模式（``alembic upgrade head --sql``）。

    离线模式不连库：表、索引、约束是否存在全都查不到。这种模式只用来把 DDL
    渲染出来供人检查，不真的执行——所以一律按「全新库」处理，把该建的都渲染
    出来。
    """
    return bool(op.get_context().as_sql)


def _create_user_input_table() -> None:
    """建 ``run_user_input`` 表（列与 :class:`app.models.run_user_input.RunUserInput` 一致）。"""
    op.create_table(
        "run_user_input",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("node_id", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="pending",
        ),
        # prompt / answer_* 是 TEXT：不能带 server_default（MySQL 1101）
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("options_json", sa.JSON(), nullable=True),
        sa.Column(
            "allow_free_text",
            sa.SmallInteger(),
            nullable=False,
            server_default="1",
        ),
        sa.Column("answer_value", sa.Text(), nullable=True),
        sa.Column("answer_label", sa.Text(), nullable=True),
        sa.Column("answered_by", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            DATETIME3,
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("answered_at", DATETIME3, nullable=True),
    )


def _render_fresh_schema() -> None:
    """离线渲染：按「全新库」把本迁移该发出的 DDL 整份渲染出来。"""
    _create_user_input_table()
    op.create_index("idx_user_input_run", "run_user_input", ["run_id", "status"])
    with op.batch_alter_table("run_approval") as batch:
        batch.drop_constraint("uk_run_approval_node", type_="unique")
        batch.create_index("idx_approval_run", ["run_id", "id"])


def upgrade() -> None:
    """建 run_user_input 表，并放开 run_approval 的 (run_id, node_id) 唯一约束。

    **可重跑**：MySQL 的 DDL 是隐式提交的，中途失败会留下「表建了一半、版本号
    还停在 0031」的库；运维重跑 ``upgrade head`` 时这条迁移会再执行一遍。所以
    建表 / 建索引 / 删约束都先看存在性——已做完的部分跳过（与 0031 同一口径）。
    离线渲染查不到存在性，按「全新库」整份渲染。
    """
    if _is_offline():
        _render_fresh_schema()
        return

    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "run_user_input" not in tables:
        _create_user_input_table()
    inspector = sa.inspect(op.get_bind())
    user_input_indexes = {
        item.get("name") for item in inspector.get_indexes("run_user_input")
    }
    if "idx_user_input_run" not in user_input_indexes:
        op.create_index(
            "idx_user_input_run", "run_user_input", ["run_id", "status"]
        )

    # run_approval：删掉旧的 (run_id, node_id) 唯一约束，换成普通索引。
    inspector = sa.inspect(op.get_bind())
    unique_names = {
        item.get("name")
        for item in inspector.get_unique_constraints("run_approval")
    }
    approval_indexes = {
        item.get("name") for item in inspector.get_indexes("run_approval")
    }
    drop_unique = "uk_run_approval_node" in unique_names
    create_index = "idx_approval_run" not in approval_indexes
    if drop_unique or create_index:
        with op.batch_alter_table("run_approval") as batch:
            if drop_unique:
                batch.drop_constraint("uk_run_approval_node", type_="unique")
            if create_index:
                batch.create_index("idx_approval_run", ["run_id", "id"])


def downgrade() -> None:
    """回退：删交互表，恢复审批节点的唯一约束。"""
    with op.batch_alter_table("run_approval") as batch:
        batch.drop_index("idx_approval_run")
        batch.create_unique_constraint(
            "uk_run_approval_node", ["run_id", "node_id"]
        )
    op.drop_index("idx_user_input_run", table_name="run_user_input")
    op.drop_table("run_user_input")