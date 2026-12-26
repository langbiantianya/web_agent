"""工具开关（``tool_setting``）的读写。

**行缺失 = 默认启用**：只有管理员在「工具配置」页显式关过的工具才会出现在
这张表里。读侧两种口径：

- :meth:`enabled_map`：给工具目录用（``name -> bool``，只含显式写过的行）；
- :meth:`disabled_names`：给 Agent 保存期校验用（被停用的名字集合）。
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tool_setting import ToolSetting


class ToolSettingRepo:
    """``tool_setting`` 表的读写。"""

    async def enabled_map(self, db: AsyncSession) -> dict[str, bool]:
        """``{工具名: 是否启用}``；只含显式写过开关的行。"""
        rows = await db.scalars(sa.select(ToolSetting))
        return {row.name: bool(row.enabled) for row in rows}

    async def disabled_names(self, db: AsyncSession) -> set[str]:
        """被停用的工具名集合。"""
        rows = await db.scalars(
            sa.select(ToolSetting.name).where(ToolSetting.enabled == 0)
        )
        return set(rows)

    async def set_enabled(
        self, db: AsyncSession, name: str, enabled: bool
    ) -> None:
        """写入一个工具开关（没有行就新建），并提交。"""
        row = await db.scalar(
            sa.select(ToolSetting).where(ToolSetting.name == name)
        )
        if row is None:
            db.add(ToolSetting(name=name, enabled=1 if enabled else 0))
        else:
            row.enabled = 1 if enabled else 0
        await db.commit()


tool_setting_repo = ToolSettingRepo()
