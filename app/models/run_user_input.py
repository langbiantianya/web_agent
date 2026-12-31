"""run_user_input 表 —— 用户交互节点的待答与回答（V4.33）。

工作流走到 ``interact`` 节点时挂起，开一条 pending 记录等人回答；答案落库后变成
``answered``。与 ``run_approval`` 一样，**这张表是审计与前端展示用的记录，不是
暂停点**——暂停点在 LangGraph checkpointer 里。

与审批表的一处差别：**没有 (run_id, node_id) 唯一约束**。环回（驳回打回、调度
派活）会让同一个交互节点在一条 run 里被走到多次，每次都是独立的一次提问。
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME3, JSON_COL, PK, Base


class RunUserInput(Base):
    """一次交互提问及其回答。"""

    __tablename__ = "run_user_input"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    # 交互节点在 definition 里的 id
    node_id: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    # pending / answered / cancelled
    status: Mapped[str] = mapped_column(
        sa.String(16), default="pending", nullable=False
    )
    # 节点上写的提问文案，原样存下来：提问卡片要能脱离 workflow 配置独立读懂
    prompt: Mapped[str] = mapped_column(sa.Text, default="")
    # 选项列表（原样存 [{value,label,description}]）：前端刷新后照它重建卡片
    options_json: Mapped[list | None] = mapped_column(JSON_COL, default=None)
    # 是否允许自由填写（1/0，与 SmallInteger 列对齐）
    allow_free_text: Mapped[int] = mapped_column(
        sa.SmallInteger, nullable=False, default=1
    )
    # 用户给出的答案：选项的 value（或自由填写的原文）
    answer_value: Mapped[str | None] = mapped_column(sa.Text, default=None)
    # 选项的展示文案（自由填写时与 answer_value 相同）
    answer_label: Mapped[str | None] = mapped_column(sa.Text, default=None)
    # 谁回答的（登录用户名）
    answered_by: Mapped[str | None] = mapped_column(sa.String(64), default=None)
    created_at: Mapped[object] = mapped_column(
        DATETIME3, server_default=sa.func.now(), nullable=False
    )
    answered_at: Mapped[object | None] = mapped_column(DATETIME3, default=None)

    __table_args__ = (
        # 支撑「查某次 run 当前的待答项」
        sa.Index("idx_user_input_run", "run_id", "status"),
    )

    @property
    def is_pending(self) -> bool:
        """是否还在等用户回答。"""
        return self.status == "pending"

    def __repr__(self) -> str:  # pragma: no cover
        """调试用摘要。"""
        return f"<RunUserInput run={self.run_id} node={self.node_id} {self.status}>"