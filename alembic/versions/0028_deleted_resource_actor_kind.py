"""admin_deleted_resource 增加 actor_kind：撤销归属按身份链区分（S5）。

Revision ID: f9b3d2c6e8a1
Revises: e6a1c4f8b9d2
Create Date: 2026-12-27

``actor_id`` 是 ``admin_user.id`` 与 ``super_admin_account.id`` 两张表各自
从 1 开始的自增主键，只比裸整数会让两个不同的人共享撤销权（租户管理员 #1
能撤销平台超管 #1 删掉的资源）。这里补一列 ``actor_kind`` 记录身份链类型，
撤销时按 ``(actor_kind, actor_id)`` 比对。

存量行不回填：快照只有 30 分钟有效期，升级前留下的记录按「身份链未知」
处理——宁可让它们撤不了（fail-closed），也不能继续接受只比整数的判断。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "f9b3d2c6e8a1"
down_revision = "e6a1c4f8b9d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """增加 actor_kind 列；存量行留 NULL（撤销时按不匹配处理）。"""
    with op.batch_alter_table("admin_deleted_resource") as batch:
        batch.add_column(sa.Column("actor_kind", sa.String(length=32), nullable=True))


def downgrade() -> None:
    """删除 actor_kind 列。"""
    with op.batch_alter_table("admin_deleted_resource") as batch:
        batch.drop_column("actor_kind")
