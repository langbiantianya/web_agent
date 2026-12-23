"""给 agent 表加运行时预算与技能注入模式（V4.15）。

Revision ID: b7c1e4f90a52
Revises: a3f8c2d61b47
Create Date: 2026-12-23

- ``max_tool_rounds``：可空整数。为空时沿用全局 ``settings.tool_max_rounds``；
  工作流节点还可以通过 ``agentOverrides.maxToolRounds`` 临时覆盖。
- ``skill_mode``：``eager``（整篇注入，存量语义不变）或 ``progressive``
  （只注入技能目录，模型按需调用 ``skill_read`` 读正文）；
- ``conversation.context_summary`` / ``context_summary_upto_id``：长会话滚动
  摘要与它覆盖到的最后一条 message.id，后续上下文只装摘要 + 水位之后的原文。

存量 Agent 一律保持 ``eager``，升级不会悄悄改变现有提示词；管理端新建表单
默认选择 ``progressive``。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "b7c1e4f90a52"
down_revision = "a3f8c2d61b47"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """新增 Agent 级工具轮次上限与技能注入模式。"""
    with op.batch_alter_table("agent") as batch:
        batch.add_column(sa.Column("max_tool_rounds", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column(
                "skill_mode",
                sa.String(length=16),
                nullable=False,
                server_default="eager",
            )
        )
    with op.batch_alter_table("conversation") as batch:
        batch.add_column(sa.Column("context_summary", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("context_summary_upto_id", sa.BigInteger(), nullable=True)
        )
    # 双保险：某些数据库在 ADD COLUMN 时不会回填 server_default，存量行显式
    # 写成 eager，与升级前「整篇正文注入」的行为一致。
    op.execute("UPDATE agent SET skill_mode = 'eager' WHERE skill_mode IS NULL")


def downgrade() -> None:
    """移除 Agent 级运行时配置列与会话摘要列。"""
    with op.batch_alter_table("conversation") as batch:
        batch.drop_column("context_summary_upto_id")
        batch.drop_column("context_summary")
    with op.batch_alter_table("agent") as batch:
        batch.drop_column("skill_mode")
        batch.drop_column("max_tool_rounds")
