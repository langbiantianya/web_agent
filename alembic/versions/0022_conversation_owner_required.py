"""会话归属收紧：owner 必填 + 删掉旧 user_id 列（V4.10）。

Revision ID: e5a2b9d6c703
Revises: b3f7c1d95ae2
Create Date: 2026-11-29

三步：

1. 给 ``conversation`` 加两列：``owner_assigned_at`` / ``owner_assigned_by``
   （归属是什么时候、由谁确认的）；
2. 建 ``conversation_owner_event`` 表——归属变更的**不可变**留痕。它落在会话
   自己的库里：管理端与客户端是**两个库**，管理端的审计表记不到这里的变更，
   而给 admin-web 开客户端库的权限正是「分库分账号」要禁止的；
3. **收紧约束**：``owner_user_id`` 改为 NOT NULL，并删掉旧的 ``user_id`` 列
   （客户端自报字段，从未参与认证与查询）。

第 3 步有前置条件：库里不能还有**无主**的会话。存量无主会话必须先由管理员
逐条确认（映射到目标用户）或导出归档——这一步由
``scripts/conversation_owner_tools.py`` 完成。**不做自动认领**：username 可被
改名、可被复用，按 username 自动认领等于把 A 的历史送给 B。

所以这里**不做**「有孤儿就跳过」的软处理，而是**直接失败并说明该怎么办**：
带着无主数据继续启动，只会把「归属不明」这个既成事实藏得更深。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql as mysql_dialect

revision = "e5a2b9d6c703"
down_revision = "b3f7c1d95ae2"
branch_labels = None
depends_on = None

DATETIME3 = sa.DateTime().with_variant(mysql_dialect.DATETIME(fsp=3), "mysql")

#: 迁移失败时给运维的处置指引。
_ORPHAN_HINT = (
    "还有 {count} 条无主会话（owner_user_id IS NULL）。"
    "请先用 scripts/conversation_owner_tools.py 逐条确认："
    "能证明归属的用 assign 写入目标用户 id，"
    "证明不了的用 archive 导出归档；"
    "确认完再重跑本次迁移。"
)


def upgrade() -> None:
    """加列、建审计表，并在无孤儿的前提下收紧归属约束。"""
    with op.batch_alter_table("conversation") as batch:
        batch.add_column(sa.Column("owner_assigned_at", DATETIME3, nullable=True))
        batch.add_column(sa.Column("owner_assigned_by", sa.String(64), nullable=True))

    op.create_table(
        "conversation_owner_event",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True),
        sa.Column("conversation_id", sa.BigInteger(), nullable=False),
        sa.Column("session_id", sa.String(64), nullable=False),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("from_user_id", sa.String(36), nullable=True),
        sa.Column("to_user_id", sa.String(36), nullable=True),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(255), nullable=True),
        sa.Column(
            "created_at", DATETIME3, server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_index(
        "idx_conv_owner_event_conversation",
        "conversation_owner_event",
        ["conversation_id"],
    )
    op.create_index(
        "idx_conv_owner_event_created",
        "conversation_owner_event",
        ["created_at"],
    )

    # 离线模式（``alembic upgrade head --sql``）里没有可查的库：只生成 SQL，
    # 真正的库上由下面的检查兜底——DDL 会在有孤儿时失败，那正是我们要的。
    if not op.get_context().as_sql:
        bind = op.get_bind()
        orphans = bind.execute(
            sa.text("SELECT count(*) FROM conversation WHERE owner_user_id IS NULL")
        ).scalar() or 0
        if orphans:
            raise RuntimeError(_ORPHAN_HINT.format(count=orphans))

    with op.batch_alter_table("conversation") as batch:
        batch.drop_index("idx_user")
        batch.drop_column("user_id")
        batch.alter_column(
            "owner_user_id", existing_type=sa.String(36), nullable=False
        )


def downgrade() -> None:
    """回滚：把归属列改回可空，补回旧的 ``user_id`` 列。

    **回滚会丢数据**：``user_id`` 列补回来时统一填 ``anonymous``，原来的
    客户端自报值找不回来；``owner_assigned_*`` 两列直接丢弃。所以降级只应该
    在「刚升级、还没写过新列」的情况下用。
    """
    with op.batch_alter_table("conversation") as batch:
        batch.alter_column(
            "owner_user_id", existing_type=sa.String(36), nullable=True
        )
        batch.add_column(
            sa.Column("user_id", sa.String(64), nullable=True, server_default="anonymous")
        )
        batch.create_index("idx_user", ["user_id", "created_at"])

    op.drop_index("idx_conv_owner_event_created", table_name="conversation_owner_event")
    op.drop_index(
        "idx_conv_owner_event_conversation", table_name="conversation_owner_event"
    )
    op.drop_table("conversation_owner_event")

    with op.batch_alter_table("conversation") as batch:
        batch.drop_column("owner_assigned_by")
        batch.drop_column("owner_assigned_at")