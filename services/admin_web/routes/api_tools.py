"""工具目录的 JSON API（V4.22）。

- ``GET  /admin/api/tools`` —— 工具目录（内置 + studio 代码执行 + MCP）与
  「智能体可用」开关；
- ``POST /admin/api/tools/{name}/toggle`` —— 切换某个工具的开关。

工具本身不能在这里定义：内置工具在代码里（``app.core.tools.TOOL_REGISTRY``）、
studio 类工具是 ``OPTIONAL_TOOLS``（studio 可用才注册）、MCP 工具在
``mcp_tool`` 快照里——「配置里不能写执行逻辑」是这套工具契约的底线（理由见
``app.core.tools``）。这里只改 ``tool_setting`` 里的开关。

权限复用「智能体」的读 / 写（:data:`PAGE_CODE` 的页面与组件也在注册表里
绑定了 ``agent.read`` / ``agent.write``）：工具配置是智能体配置的一部分。
"""

from __future__ import annotations

from typing import Any

from ludic.web import Request

from app.repo.tool_setting_repo import tool_setting_repo
from services.admin_web.api_support import (
    ApiError,
    api_route,
    authorize,
    json_response,
    parse_enabled,
    read_json_body,
    tenant_of,
)
from services.admin_web.audit import audit_principal_action
from services.admin_web.tool_catalog import tool_catalog

PAGE_CODE = "tools"
TABLE_COMPONENT_CODE = "tool_table"
TOGGLE_COMPONENT_CODE = "tool_toggle"


async def _find_item(db: Any, tenant_id: str, name: str) -> dict[str, Any] | None:
    """在目录里按工具名找一条。"""
    for entry in await tool_catalog(db, tenant_id):
        if entry["name"] == name:
            return entry
    return None


def register(app: Any) -> None:
    """把工具目录的 JSON API 挂到 app 上。"""

    @app.get("/admin/api/tools")
    @api_route
    async def api_tools_list(request: Request):
        """列出全部工具（内置 + MCP）与「智能体可用」开关。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=TABLE_COMPONENT_CODE, write=False
        )
        try:
            items = await tool_catalog(db, tenant_of(principal, request))
            return json_response({"items": items, "total": len(items)})
        finally:
            await db.close()

    @app.post("/admin/api/tools/{name}/toggle")
    @api_route
    async def api_tools_toggle(name: str, request: Request):
        """切换某个工具的「智能体可用」开关。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=TOGGLE_COMPONENT_CODE, write=True
        )
        try:
            tenant_id = tenant_of(principal, request)
            body = await read_json_body(request)
            enabled = parse_enabled(body)
            item = await _find_item(db, tenant_id, name)
            if item is None:
                raise ApiError("missing", "工具不存在", status_code=404)
            if not enabled and item["usedBy"]:
                raise ApiError(
                    "tool_in_use",
                    f"该工具仍被 {len(item['usedBy'])} 个智能体引用，不能停用",
                    status_code=409,
                )
            if enabled and not item["available"]:
                # 不可用的原因分两种：MCP 服务器被停用，或 studio 未就绪
                # （未配置 / 连不上）。两者都只能先修来源，不能硬启用。
                message = (
                    "studio 未就绪（未配置或连不上），代码执行类工具暂时不可用"
                    if item["source"] == "studio"
                    else "所属 MCP 服务器已停用，请先在「MCP 服务器」里启用它"
                )
                raise ApiError("tool_unavailable", message, status_code=409)
            await tool_setting_repo.set_enabled(db, name, enabled)
            await audit_principal_action(
                db,
                principal,
                action="tool.toggle",
                target_type="tool",
                target_id=name,
                tenant_id=tenant_id,
                detail={"enabled": enabled},
            )
            await db.commit()
            updated = await _find_item(db, tenant_id, name)
            return json_response({"item": updated or item})
        finally:
            await db.close()
