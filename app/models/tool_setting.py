"""智能体工具目录的「智能体可用」开关（V4.22）。

「工具配置」页只决定一件事：哪些工具**对智能体可见**。工具本身仍然只从
代码（内置 :data:`app.core.tools.TOOL_REGISTRY`）与 MCP 快照（``mcp_tool``）
来——配置里不能定义执行逻辑，那等于把执行入口交给表单（见 ``app.core.tools``
的设计说明）。所以这里只存一个开关：

- ``name``：工具名——内置名（``calc`` / ``skill_read`` …）或 MCP 限定名
  （``mcp__<server>__<tool>``）；
- ``enabled``：1 = 智能体可选，0 = 已停用。

**没有行 = 默认启用**：升级不会改变任何现有行为，新发现的 MCP 工具也不用
先来这里点一下才能被智能体绑定。
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import DATETIME3, PK, Base


class ToolSetting(Base):
    """一个工具的「智能体可用」开关。"""

    __tablename__ = "tool_setting"

    id: Mapped[int] = mapped_column(PK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(sa.String(128), nullable=False, unique=True)
    enabled: Mapped[int] = mapped_column(sa.SmallInteger, nullable=False, default=1)
    created_at: Mapped[object] = mapped_column(
        DATETIME3, server_default=sa.func.now(), nullable=False
    )
    updated_at: Mapped[object] = mapped_column(
        DATETIME3,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
        nullable=False,
    )

    def __repr__(self) -> str:  # pragma: no cover
        """调试用摘要。"""
        return f"<ToolSetting {self.name} enabled={self.enabled}>"
