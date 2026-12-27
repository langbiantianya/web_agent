"""conversation 表 —— 会话（设计文档 §4.2）。

**归属字段从「可空」收紧为「必填」**（V4.10）：会话的归属者是**不可变的
``app_user.id``**，不再允许「无主」。为此配套三件事：

- 显式的归属映射与归档工具（``scripts/conversation_owner_tools.py``）——
  存量无主会话由管理员**逐条确认**后写入目标用户，或导出归档；**绝不按
  username 自动认领**（username 可被改名、可被复用，自动认领等于把 A 的历史
  送给 B）；
- ``owner_assigned_at`` / ``owner_assigned_by``：写明归属是什么时候、由谁确认的。

无法证明归属的会话走**归档通道**：导出（含消息正文）后移出在线表，而不是留在
表里当无主——归属字段收紧为必填之后，「无主」这个状态在在线表里不再存在。

旧的 ``user_id`` 列（客户端自报字段）已删除——它从来没有参与过认证或查询，
留着只会让人误以为它是归属依据。
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME3, PK, Base
from app.models.enums import ConversationStatus


class Conversation(Base):
    __tablename__ = "conversation"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    tenant_id: Mapped[str] = mapped_column(
        sa.String(64), nullable=False, default="default"
    )
    owner_user_id: Mapped[str] = mapped_column(
        sa.String(36),
        sa.ForeignKey("app_user.id", name="fk_conversation_owner"),
        nullable=False,
    )
    workflow_id: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(sa.String(255), default="")
    status: Mapped[str] = mapped_column(
        sa.String(16), default=ConversationStatus.ACTIVE.value, nullable=False
    )
    # 长会话记忆压缩（V4.15）：旧消息的滚动摘要，以及摘要覆盖到的最后一条
    # message.id。之后的新消息仍按原文装入上下文。
    context_summary: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    context_summary_upto_id: Mapped[int | None] = mapped_column(
        sa.BigInteger, nullable=True
    )
    # 会话当前占位的活跃 run id（审查 M1）。「同一会话不允许并发两个 run」的
    # 守卫靠条件 UPDATE ``WHERE active_run_id IS NULL`` 原子抢占这一列，而不是
    # 先查后写——SQLite 不渲染 FOR UPDATE，MySQL/PG 上请求级事务的读快照也
    # 可能早于并发请求的提交。run 到终态（``run_repo.finish``）时清零。
    active_run_id: Mapped[int | None] = mapped_column(sa.BigInteger, nullable=True)
    # 归属是什么时候、由谁确认的。空表示这条会话在写入时就有主人（正常路径）。
    owner_assigned_at: Mapped[object | None] = mapped_column(DATETIME3, nullable=True)
    owner_assigned_by: Mapped[str | None] = mapped_column(
        sa.String(64), nullable=True
    )
    created_at: Mapped[object] = mapped_column(
        sa.DateTime, server_default=sa.func.now(), nullable=False
    )
    updated_at: Mapped[object] = mapped_column(
        sa.DateTime,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
        nullable=False,
    )

    __table_args__ = (
        sa.UniqueConstraint(
            "tenant_id", "session_id", name="uq_conversation_tenant_session"
        ),
        sa.Index(
            "idx_conversation_tenant_owner_updated",
            "tenant_id",
            "owner_user_id",
            "updated_at",
            "id",
        ),
        # 支撑 run 终态时按 active_run_id 清占位
        sa.Index("idx_conversation_active_run", "active_run_id"),
    )

    def __repr__(self) -> str:  # pragma: no cover
        """调试用摘要。用 session_id 而非自增 id，因为前端持有的是 session_id。"""
        return f"<Conversation {self.session_id}>"
