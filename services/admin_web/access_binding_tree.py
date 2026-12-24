"""合并后的「权限管理」页：页面 / 组件「所需权限」的整树保存（V4.18）。

语义与逐个保存的旧端点对齐，只是把「页面」与「组件」两棵树合成一次保存：

- **全局范围**：整组替换该页面 / 组件的全局绑定；关键页面不能为空；
- **租户范围**：非空 = 整组替换该租户的覆盖；**空数组 = 删掉覆盖、回落
  全局**（等价于旧接口的 reset）。

先把全部条目校验完再写库：任何一条不合法，整批都不落地。调用方负责
``commit``——校验失败时抛 :class:`ApiError`，事务里不会留下半棵树。
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from app.models.admin_control import (
    AdminComponentDefinition,
    AdminComponentPermission,
    AdminPageDefinition,
    AdminPagePermission,
    permission_binding_scope,
)
from services.admin_web.access_api import may_bind_permissions, parse_api_permissions
from services.admin_web.access_policy import CRITICAL_PAGES
from services.admin_web.api_support import ApiError
from services.admin_web.audit import audit_principal_action

__all__ = ["save_binding_tree"]


async def save_binding_tree(
    db: Any,
    principal: Any,
    tenant_id: str | None,
    raw_pages: Any,
    raw_components: Any,
) -> dict[str, Any]:
    """整棵树保存页面 / 组件「所需权限」，先把全部条目校验完再落库。"""
    if raw_pages is None:
        raw_pages = {}
    if raw_components is None:
        raw_components = {}
    if not isinstance(raw_pages, dict) or not isinstance(raw_components, dict):
        raise ApiError(
            "invalid_input",
            "pages / components 必须是 {键: 权限数组} 对象",
            status_code=400,
        )
    if not raw_pages and not raw_components:
        raise ApiError("invalid_input", "没有要保存的绑定", status_code=400)

    planned_pages: list[tuple[str, list[tuple[str, str]]]] = []
    for page_code, raw_permissions in raw_pages.items():
        definition = await db.get(AdminPageDefinition, str(page_code))
        if definition is None:
            raise ApiError("not_found", f"页面不存在：{page_code}", status_code=404)
        permissions = parse_api_permissions(raw_permissions)
        if tenant_id is None and definition.code in CRITICAL_PAGES and not permissions:
            raise ApiError(
                "invalid_input",
                f"关键页面不能被完全关闭：{definition.code}",
                status_code=400,
                field_errors={"permissions": "关键页面不能被完全关闭"},
            )
        if permissions and not await may_bind_permissions(db, principal, permissions):
            raise ApiError("forbidden", "不能绑定超出自身范围的权限", status_code=403)
        planned_pages.append((definition.code, permissions))

    planned_components: list[tuple[str, str, list[tuple[str, str]]]] = []
    for key, raw_permissions in raw_components.items():
        page_code, _, component_code = str(key).partition("/")
        definition = await db.get(
            AdminComponentDefinition, (page_code, component_code)
        )
        if definition is None:
            raise ApiError("not_found", f"组件不存在：{key}", status_code=404)
        permissions = parse_api_permissions(raw_permissions)
        if permissions and not await may_bind_permissions(db, principal, permissions):
            raise ApiError("forbidden", "不能绑定超出自身范围的权限", status_code=403)
        planned_components.append((page_code, component_code, permissions))

    for page_code, permissions in planned_pages:
        scope = (
            AdminPagePermission.tenant_id.is_(None)
            if tenant_id is None
            else AdminPagePermission.tenant_id == tenant_id
        )
        await db.execute(
            sa.delete(AdminPagePermission).where(
                AdminPagePermission.page_code == page_code, scope
            )
        )
        for object_name, action in permissions:
            db.add(
                AdminPagePermission(
                    tenant_id=tenant_id,
                    binding_scope=permission_binding_scope(tenant_id),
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
            tenant_id=tenant_id,
            detail={
                "scope": permission_binding_scope(tenant_id),
                "permissions": [f"{name}.{action}" for name, action in permissions],
                "via": "workspace",
            },
        )

    for page_code, component_code, permissions in planned_components:
        scope = (
            AdminComponentPermission.tenant_id.is_(None)
            if tenant_id is None
            else AdminComponentPermission.tenant_id == tenant_id
        )
        await db.execute(
            sa.delete(AdminComponentPermission).where(
                AdminComponentPermission.page_code == page_code,
                AdminComponentPermission.component_code == component_code,
                scope,
            )
        )
        for object_name, action in permissions:
            db.add(
                AdminComponentPermission(
                    tenant_id=tenant_id,
                    binding_scope=permission_binding_scope(tenant_id),
                    page_code=page_code,
                    component_code=component_code,
                    object_name=object_name,
                    action_name=action,
                )
            )
        await audit_principal_action(
            db,
            principal,
            action="admin_ui.component_permissions.update",
            target_type="admin_component",
            target_id=f"{page_code}/{component_code}",
            tenant_id=tenant_id,
            detail={
                "scope": permission_binding_scope(tenant_id),
                "permissions": [f"{name}.{action}" for name, action in permissions],
                "via": "workspace",
            },
        )

    return {
        "pages": {
            page_code: [f"{name}.{action}" for name, action in permissions]
            for page_code, permissions in planned_pages
        },
        "components": {
            f"{page_code}/{component_code}": [
                f"{name}.{action}" for name, action in permissions
            ]
            for page_code, component_code, permissions in planned_components
        },
    }