"""给 agent 表加编排工作流列（V4.14）。

Revision ID: a3f8c2d61b47
Revises: e5a2b9d6c703
Create Date: 2026-12-21

现代智能体不是一条提示词，而是「指令 + 能力 + 编排」的组合。这一列把
「这个智能体的编排工作流」绑到 Agent 上：

- ``workflow_code``：可空。指向 ``workflow.code``，表示该智能体的默认执行
  编排；为空表示这个 Agent 只能被工作流节点引用，不能作为会话入口。
- 索引：``idx_agent_workflow``。删/停工作流前要反查「有没有智能体绑定它」。

存量 Agent 全部是 ``NULL``：升级后行为不变（它们本来也只是节点级智能体），
管理员可以在后台逐个绑定编排。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "a3f8c2d61b47"
down_revision = "e5a2b9d6c703"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """新增可空的编排工作流编码列与查询索引。"""
    with op.batch_alter_table("agent") as batch:
        batch.add_column(
            sa.Column("workflow_code", sa.String(length=64), nullable=True)
        )
        batch.create_index("idx_agent_workflow", ["workflow_code"], unique=False)


def downgrade() -> None:
    """移除 Agent→编排工作流绑定。"""
    with op.batch_alter_table("agent") as batch:
        batch.drop_index("idx_agent_workflow")
        batch.drop_column("workflow_code")
