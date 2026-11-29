"""会话归属变更的审计表（V4.10）。

**为什么单独一张表**：会话归属的判定只在 Python 侧（会话 Cookie + CSRF + Casbin），
而管理端与客户端是**两个库**（``ADMIN_DATABASE_URL`` 与 ``DATABASE_URL``）。
归属变更发生在**客户端库**（conversation 在那边），所以管理端自己的
``admin_audit`` 表记不到这件事——除非给 admin-web 开客户端库的权限，而那正是
「分库分账号」要禁止的。

于是这张表落在会话自己的库里：改一次归属，就在这里留下一行**不可变**的记录
（谁、什么时候、把哪个会话从谁改成了谁、为什么）。

它是**_append-only_**：没有更新与删除路径，只有插入。
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME3, PK, Base

#: 归属变更的动作。
#:
#: ``assign`` —— 把会话确认给某个用户；``export`` —— 导出后移出在线表
#: （归档通道）。两者都是 append-only 留痕。
ACTION_ASSIGN = "assign"
ACTION_EXPORT = "export"


class ConversationOwnerEvent(Base):
    """一次会话归属变更的留痕。"""

    __tablename__ = "conversation_owner_event"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    session_id: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    tenant_id: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    #: ``assign`` / ``archive`` / ``export``。
    action: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    #: 变更前的主人；原来无主时为空。
    from_user_id: Mapped[str | None] = mapped_column(sa.String(36), nullable=True)
    #: 变更后的主人；归档/导出时为空。
    to_user_id: Mapped[str | None] = mapped_column(sa.String(36), nullable=True)
    #: 谁做的这件事（管理员用户名或运维标识）。
    actor: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    #: 为什么要改——人工确认的依据。
    reason: Mapped[str | None] = mapped_column(sa.String(255), nullable=True)
    created_at: Mapped[object] = mapped_column(
        DATETIME3, server_default=sa.func.now(), nullable=False
    )

    __table_args__ = (
        sa.Index("idx_conv_owner_event_conversation", "conversation_id"),
        sa.Index("idx_conv_owner_event_created", "created_at"),
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ConversationOwnerEvent {self.action} {self.session_id}>"