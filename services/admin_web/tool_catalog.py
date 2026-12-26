"""智能体工具目录（管理员视角）：内置工具 + MCP 工具 + 可用开关（V4.22）。

同一份数据两处用：

- 「工具配置」页（``GET /admin/api/tools``）：全部工具、是否对智能体可用、
  参数 Schema 与被哪些智能体引用；
- Agent 表单的「工具」下拉（``GET /admin/api/agents`` 的 ``options.tools``）：
  只取 :data:`OPTION_FIELDS` 里的精简字段，不把参数 Schema 塞进列表响应。

**工具不是在这张表里定义的**：内置工具来自 :data:`app.core.tools.TOOL_REGISTRY`，
MCP 工具来自 ``mcp_tool`` 快照；这里只把两处拼成一个目录，再叠加上
``tool_setting`` 里的开关（**没有行 = 默认启用**）。
"""

from __future__ import annotations

from typing import Any

from app.core.tools import TOOL_REGISTRY
from app.repo.agent_repo import agent_repo
from app.repo.mcp_repo import mcp_server_repo, mcp_tool_repo
from app.repo.tool_setting_repo import tool_setting_repo

#: Agent 表单的「工具」下拉需要的字段（不含参数 Schema 与引用者）。
OPTION_FIELDS = (
    "name",
    "description",
    "source",
    "serverCode",
    "serverName",
    "enabled",
    "available",
)

#: 没有参数 Schema 时的占位（与 ``/api/tools`` 的口径一致）。
_EMPTY_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}


def _entry(
    *,
    name: str,
    description: str,
    parameters: dict[str, Any] | None,
    source: str,
    server_code: str | None,
    server_name: str | None,
    available: bool,
    enabled: bool,
    used_by: list[str],
) -> dict[str, Any]:
    """拼一条目录项；字段与前端 ``ToolCatalogItem`` 对齐。"""
    return {
        "name": name,
        "description": description,
        "parameters": parameters or _EMPTY_SCHEMA,
        "source": source,
        "serverCode": server_code,
        "serverName": server_name,
        "enabled": enabled,
        "available": available,
        "usedBy": list(used_by),
    }


async def tool_catalog(db: Any, tenant_id: str | None) -> list[dict[str, Any]]:
    """列出全部工具：内置注册表在前、MCP 快照在后。

    ``available`` 表示**来源**当前是否可用：内置工具恒为真；MCP 工具要求
    所属服务器已启用（服务器停用后它的工具在 Agent 保存期也会被拒）。
    """
    settings = await tool_setting_repo.enabled_map(db)
    used = await agent_repo.tool_binding_map(db, tenant_id)

    items: list[dict[str, Any]] = []
    for spec in sorted(TOOL_REGISTRY.values(), key=lambda item: item.name):
        items.append(
            _entry(
                name=spec.name,
                description=spec.description,
                parameters=spec.parameters,
                source="builtin",
                server_code=None,
                server_name=None,
                available=True,
                enabled=settings.get(spec.name, True),
                used_by=used.get(spec.name, []),
            )
        )

    servers = await mcp_server_repo.map_by_id(db, tenant_id=tenant_id)
    for row in await mcp_tool_repo.list_all(db, tenant_id=tenant_id):
        server = servers.get(row.server_id)
        server_enabled = bool(server is not None and server.enabled)
        items.append(
            _entry(
                name=row.qualified_name,
                description=row.description or f"MCP 工具 {row.tool_name}",
                parameters=row.input_schema,
                source="mcp",
                server_code=server.code if server is not None else None,
                server_name=server.name if server is not None else None,
                available=server_enabled,
                enabled=settings.get(row.qualified_name, True),
                used_by=used.get(row.qualified_name, []),
            )
        )
    return items


def compact_options(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把完整目录压成 Agent 表单「工具」下拉的选项。"""
    return [{key: item.get(key) for key in OPTION_FIELDS} for item in items]
