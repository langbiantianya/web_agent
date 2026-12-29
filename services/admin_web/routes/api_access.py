"""页面权限配置的 JSON API（V4.10）。

给 SvelteKit 前端用。页面层下线后这里是唯一的实现：Casbin 绑定校验与审计
动作都只此一份。请求体是 JSON、CSRF 令牌从 ``X-CSRF-Token`` 头取、失败返回
JSON。

**绑定是按页面整组替换的**，不是逐条增删：一次保存先删掉该页面的旧绑定，
再写入新绑定。这样不会出现「勾了一半的权限」这种中间状态——整组替换的
语义与页面层时代一致。多租户已删除，绑定不再分作用域。
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from ludic.web import Request

from app.models.admin_control import (
    AdminPageDefinition,
    AdminPagePermission,
)
from services.admin_web.access_api import (
    parse_api_permissions,
    permission_catalog,
)
from services.admin_web.access_policy import CRITICAL_PAGES
from services.admin_web.api_support import (
    ApiError,
    api_route,
    authorize,
    json_response,
    read_json_body,
)
from services.admin_web.access_tree import permission_tree, save_permission_tree
from services.admin_web.audit import audit_principal_action
from services.admin_web.registry import page_spec
from services.admin_web.access_api import (
    bindable_permissions,
    may_bind_permissions,
)

PAGE_CODE = "access"
COMPONENT_CODE = "binding_tree"


def _page_payload(definition: Any, bindings: list[dict[str, Any]]) -> dict[str, Any]:
    """把页面定义与它的绑定投影成前端形状。"""
    spec = page_spec(definition.code)
    return {
        "code": definition.code,
        "title": definition.title,
        "navGroup": definition.nav_group,
        "navOrder": definition.nav_order,
        "enabled": bool(definition.enabled),
        "accessMode": definition.access_mode,
        "critical": definition.code in CRITICAL_PAGES,
        "recommended": [f"{name}.{action}" for name, action in spec.permissions]
        if spec is not None
        else [],
        "bindings": bindings,
    }


def _group_bindings(rows: list[Any]) -> dict[str, list[dict[str, Any]]]:
    """把绑定行按页面分组。"""
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(row.page_code, []).append(
            f"{row.object_name}.{row.action_name}"
        )
    return {
        code: [{"permissions": sorted(permissions)}]
        for code, permissions in grouped.items()
    }


def register(app: Any) -> None:
    """把页面权限的 JSON API 挂到 app 上。"""

    @app.get("/admin/api/access/pages")
    @api_route
    async def api_access_pages_list(request: Request):
        """列出全部页面定义与当前可见范围内的绑定。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=False
        )
        try:
            definitions = list(
                await db.scalars(
                    sa.select(AdminPageDefinition).order_by(
                        AdminPageDefinition.nav_order, AdminPageDefinition.code
                    )
                )
            )
            rows = list(await db.scalars(sa.select(AdminPagePermission)))
            grouped = _group_bindings(rows)
            bindable = await bindable_permissions(db, principal)
            items = [
                _page_payload(definition, grouped.get(definition.code, []))
                for definition in definitions
            ]
            return json_response(
                {
                    "items": items,
                    "permissionOptions": permission_catalog(bindable),
                    # 权限树（V4.14）：导航分组 → 页面 → 权限。前端页面按它渲染
                    # 三态复选框树；``items`` / ``permissionOptions`` 保留给旧调用方。
                    "tree": permission_tree(
                        definitions, {f"{name}.{action}" for name, action in bindable}
                    ),
                }
            )
        finally:
            await db.close()

    @app.put("/admin/api/access/pages/{page_code}")
    @api_route
    async def api_access_pages_save(page_code: str, request: Request):
        """保存或重置页面权限绑定。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            definition = await db.get(AdminPageDefinition, page_code)
            if definition is None:
                raise ApiError("not_found", "页面不存在", status_code=404)
            operation = str(body.get("operation") or "save")
            if operation not in {"save", "reset"}:
                raise ApiError(
                    "invalid_input", "operation 只能是 save 或 reset", status_code=400
                )
            if operation == "reset":
                if page_code in CRITICAL_PAGES:
                    raise ApiError(
                        "invalid_input", "关键页面不能被完全关闭", status_code=400
                    )
                await db.execute(
                    sa.delete(AdminPagePermission).where(
                        AdminPagePermission.page_code == page_code,
                    )
                )
                await audit_principal_action(
                    db,
                    principal,
                    action="admin_ui.page_permissions.reset",
                    target_type="admin_page",
                    target_id=page_code,
                )
                await db.commit()
                return json_response(
                    {"item": {"pageCode": page_code, "permissions": []}}
                )
            permissions = parse_api_permissions(body.get("permissions"))
            if page_code in CRITICAL_PAGES and not permissions:
                raise ApiError(
                    "invalid_input", "关键页面不能被完全关闭", status_code=400
                )
            if not await may_bind_permissions(db, principal, permissions):
                raise ApiError(
                    "forbidden", "不能绑定超出自身范围的权限", status_code=403
                )
            await db.execute(
                sa.delete(AdminPagePermission).where(
                    AdminPagePermission.page_code == page_code,
                )
            )
            for object_name, action in permissions:
                db.add(
                    AdminPagePermission(
                        page_code=page_code,
                        object_name=object_name,
                        action_name=action,
                    )
                )
            await audit_principal_action(
                db,
                principal,
                action="admin_ui.page_permissions.update",
                target_type="admin_page",
                target_id=page_code,
                detail={
                    "permissions": [f"{name}.{action}" for name, action in permissions],
                },
            )
            await db.commit()
            return json_response(
                {
                    "item": {
                        "pageCode": page_code,
                        "permissions": [
                            f"{name}.{action}" for name, action in permissions
                        ],
                    }
                }
            )
        finally:
            await db.close()

    @app.put("/admin/api/access/pages")
    @api_route
    async def api_access_pages_save_tree(request: Request):
        """按权限树整棵保存页面权限（V4.14）。

        请求体：``{"pages": {"页面 code": ["对象.操作", ...]}}``。
        语义与原子性（先全量校验、后写库）都在
        :func:`services.admin_web.access_tree.save_permission_tree` 里。
        """
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            saved = await save_permission_tree(db, principal, body.get("pages"))
            await db.commit()
            return json_response({"saved": saved})
        finally:
            await db.close()
