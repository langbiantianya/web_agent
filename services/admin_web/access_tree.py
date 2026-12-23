"""页面权限树：形状投影与整树保存（V4.14）。

页面权限配置从「逐页打勾的矩阵」换成大部分 admin 后台用的权限树：
**导航分组 → 页面 → 权限**。这个模块只放两件纯逻辑：

- :func:`permission_tree`：把页面定义投影成三层树，并标出每个叶子能不能绑；
- :func:`save_permission_tree`：整棵树一次性保存（先全量校验，再写库）。

路由（``routes/api_access.py``）只做鉴权与响应封装。把逻辑放在这里有两个
原因：路由模块有 350 行上限；以及「树里哪些叶子可绑」与「保存时哪些权限
可以绑」必须同源——分在两处迟早会一边放行、一边 403。
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from app.models.admin_control import (
    AdminPageDefinition,
    AdminPagePermission,
    permission_binding_scope,
)
from services.admin_web.access_api import (
    may_bind_permissions,
    parse_api_permissions,
)
from services.admin_web.access_policy import (
    CRITICAL_PAGES,
    PERMISSION_DESCRIPTIONS,
    permission_id,
)
from services.admin_web.api_support import ApiError
from services.admin_web.audit import audit_principal_action
from services.admin_web.registry import page_spec


def permission_tree(
    definitions: list[Any], bindable_ids: set[str]
) -> list[dict[str, Any]]:
    """把页面定义组织成「导航分组 → 页面 → 权限」三层权限树。

    大部分 admin 后台的权限配置都是一棵树：模块（导航分组）下面挂页面，
    页面下面挂这个页面需要的权限（``对象.操作``）；勾父节点 = 全选子节点，
    部分勾选时父节点显示半选。前端只负责渲染与三态计算，树本身的形状与
    每个叶子能不能绑（``bindable``）由这里算——两者必须与保存时
    ``may_bind_permissions`` 的口径一致。

    Args:
        definitions: 已经按 ``nav_order``、``code`` 排好序的页面定义行。
        bindable_ids: 当前管理员有权绑定的权限 id 集合（``对象.操作``）。

    Returns:
        分组列表；每项 ``{"key", "label", "pages": [...]}``，页面里带
        ``permissions`` 叶子（``{"id", "object", "action", "description", "bindable"}``）。
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for definition in definitions:
        spec = page_spec(definition.code)
        permissions = list(spec.permissions) if spec is not None else []
        leaves = [
            {
                "id": permission_id(permission),
                "object": permission[0],
                "action": permission[1],
                "description": PERMISSION_DESCRIPTIONS.get(permission[0], ""),
                "bindable": permission_id(permission) in bindable_ids,
            }
            for permission in permissions
        ]
        groups.setdefault(definition.nav_group or "Other", []).append(
            {
                "code": definition.code,
                "title": definition.title,
                "route": definition.route_key,
                "critical": definition.code in CRITICAL_PAGES,
                "permissions": leaves,
            }
        )
    return [
        {"key": group, "label": group, "pages": pages} for group, pages in groups.items()
    ]


async def save_permission_tree(
    db: Any,
    principal: Any,
    tenant_id: str | None,
    raw_pages: Any,
) -> list[dict[str, Any]]:
    """按权限树整棵保存某个租户范围的页面权限。

    语义与单页保存（``PUT /admin/api/access/pages/{page_code}``）逐条对齐，
    只是把「一次一页」换成「一次一棵树」：

    - 全局范围：整组替换该页的全局绑定；**关键页面不能为空**；
    - 租户范围：非空 = 整组替换该租户的覆盖；**空数组 = 删掉覆盖、回落到全局**
      （等价于单页接口的 reset）。

    校验先全量做、写库放最后：任何一页不合法，整批都不落地。调用方负责
    ``commit``——校验失败时抛 :class:`ApiError`，事务里不会留下半棵树。
    """
    if not isinstance(raw_pages, dict) or not raw_pages:
        raise ApiError(
            "invalid_input",
            "pages 必须是非空的 {页面: 权限数组} 对象",
            status_code=400,
        )
    planned: list[tuple[str, list[tuple[str, str]]]] = []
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
        planned.append((definition.code, permissions))

    for page_code, permissions in planned:
        scope_clause = (
            AdminPagePermission.tenant_id.is_(None)
            if tenant_id is None
            else AdminPagePermission.tenant_id == tenant_id
        )
        await db.execute(
            sa.delete(AdminPagePermission).where(
                AdminPagePermission.page_code == page_code, scope_clause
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
                "via": "tree",
            },
        )
    return [
        {
            "pageCode": page_code,
            "tenantId": tenant_id,
            "permissions": [f"{name}.{action}" for name, action in permissions],
        }
        for page_code, permissions in planned
    ]
