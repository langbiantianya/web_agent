"""新增 tool_setting 表：智能体可用的工具开关（V4.22）。

Revision ID: e6a1c4f8b9d2
Revises: d5b8e3c1f047
Create Date: 2026-12-26

「工具配置」页决定哪些工具对智能体可见。工具本身仍然只来自内置注册表
（``app.core.tools.TOOL_REGISTRY``）与 MCP 快照（``mcp_tool``），这张表只存
一个开关：``name`` 是工具名，``enabled=0`` 表示已停用。

**没有行 = 默认启用**，所以升级不需要回填存量数据，也不会改变任何现有行为。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql as mysql_dialect

revision = "e6a1c4f8b9d2"
down_revision = "d5b8e3c1f047"
branch_labels = None
depends_on = None

DATETIME3 = sa.DateTime().with_variant(mysql_dialect.DATETIME(fsp=3), "mysql")


def upgrade() -> None:
    """创建工具开关表。"""
    op.create_table(
        "tool_setting",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("enabled", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column(
            "created_at", DATETIME3, nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", DATETIME3, nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint("name", name="uq_tool_setting_name"),
    )


def downgrade() -> None:
    """删除工具开关表。"""
    op.drop_table("tool_setting")
