"""「权限管理」合并页的 JSON API（V4.18）。

- ``GET  /admin/api/access/workspace`` —— 角色 + 权限树 + 绑定一次取齐；
- ``PUT  /admin/api/access/bindings``  —— 整棵树保存「页面 / 组件所需权限」。

角色本身的增删改仍走 ``api_access_roles_write`` 的老端点：合并的是**页面**，
不是存储模型——Casbin p/g 规则与两张绑定表原样保留。
"""

from __future__ import annotations

from typing import Any

from ludic.web import Request

from services.admin_web.access_api import resolve_tenant
from services.admin_web.access_binding_tree import save_binding_tree
from services.admin_web.access_workspace import workspace_payload
from services.admin_web.api_support import (
    api_route,
    authorize,
    json_response,
    read_json_body,
)

PAGE_CODE = "access"
COMPONENT_CODE = "binding_tree"


def register(app: Any) -> None:
    """把合并页需要的两个端点挂到 app 上。"""

    @app.get("/admin/api/access/workspace")
    @api_route
    async def api_access_workspace(request: Request):
        """一次取齐角色、权限树与页面 / 组件绑定。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=False
        )
        try:
            return json_response(await workspace_payload(db, principal))
        finally:
            await db.close()

    @app.put("/admin/api/access/bindings")
    @api_route
    async def api_access_bindings_save(request: Request):
        """整棵树保存某个范围的页面 / 组件「所需权限」。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            tenant_id = resolve_tenant(principal, body.get("tenantId"))
            saved = await save_binding_tree(
                db, principal, tenant_id, body.get("pages"), body.get("components")
            )
            await db.commit()
            return json_response({"saved": saved})
        finally:
            await db.close()
