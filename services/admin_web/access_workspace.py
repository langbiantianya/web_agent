"""合并后的「权限管理」页：工作区投影（V4.18）。

原先「页面权限」「组件权限」「角色与权限」是三个页面：管理员要给一个角色
配权限，得在三个页面之间来回对照——页面要哪些权限、组件要哪些权限、角色
又拿到了哪些权限。V4.18 把它们收成**一张「角色 × 权限树」页面**（成熟的
admin 后台，例如若依，用的就是「角色列表 + 菜单权限树」）：

- 树：导航分组 → 页面 → 组件 → 权限点（``对象.操作``）；
- 每个页面 / 组件节点带两份叶子：
  - ``required``：全局「所需权限」绑定——角色权限树按它投影（这个页面 /
    组件要哪些权限，才知道该给角色勾什么）；
  - ``permissions``：可勾选的候选权限——注册表推荐 ∪ 任一范围已绑定的权限，
    「所需权限」视图按它渲染（要能补绑，不能只显示已经绑过的）；
- ``otherPermissions``：没有被任何页面 / 组件要求的可绑权限（例如
  ``admin_user.read``、``cross_tenant.*``），角色权限树把它们收进
  「其他权限」分组，否则角色身上的这些权限在树上无处可勾。

这个模块只做读取投影；保存语义在 ``access_binding_tree.py``，路由在
``routes/api_access_workspace.py``。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import sqlalchemy as sa

from app.models.admin_control import (
    AdminComponentDefinition,
    AdminComponentPermission,
    AdminPageDefinition,
    AdminPagePermission,
)
from services.admin_web.access_api import (
    available_tenants,
    bindable_permissions,
    mapping_counts,
    permission_catalog,
)
from services.admin_web.access_policy import (
    CRITICAL_PAGES,
    PERMISSION_DESCRIPTIONS,
    permission_id,
    role_domains,
    role_summary_rows,
)
from services.admin_web.rbac import casbin_service
from services.admin_web.registry import page_spec

__all__ = ["workspace_payload"]


def _group_scopes(
    rows: Iterable[Any], key_of: Callable[[Any], str]
) -> dict[str, list[dict[str, Any]]]:
    """把绑定行按「页面 / 组件」聚合：key → [{tenantId, permissions}]。"""
    grouped: dict[str, dict[str | None, set[str]]] = {}
    for row in rows:
        scopes = grouped.setdefault(key_of(row), {})
        scopes.setdefault(row.tenant_id, set()).add(
            f"{row.object_name}.{row.action_name}"
        )
    return {
        key: [
            {"tenantId": tenant_id, "permissions": sorted(values)}
            for tenant_id, values in sorted(
                scopes.items(), key=lambda item: (item[0] is not None, item[0] or "")
            )
        ]
        for key, scopes in grouped.items()
    }


def _global_permissions(bindings: list[dict[str, Any]]) -> list[str]:
    """取一组绑定里「全局」那一份的权限；没有全局绑定就退回升集。

    权限树按全局绑定投影：租户覆盖只是「这个租户换一套要求」，不该改变
    树本身长什么样。页面上没有任何全局绑定时（不该发生，但别让树空掉）
    用所有范围里出现过的权限兜底，至少让管理员能看见并修。
    """
    for binding in bindings:
        if binding["tenantId"] is None:
            return list(binding["permissions"])
    merged: set[str] = set()
    for binding in bindings:
        merged.update(binding["permissions"])
    return sorted(merged)


def _leaf(permission: str, bindable_ids: set[str]) -> dict[str, Any]:
    """把 ``对象.操作`` 投影成权限树叶子。"""
    object_name, _, action = permission.partition(".")
    return {
        "id": permission,
        "object": object_name,
        "action": action,
        "description": PERMISSION_DESCRIPTIONS.get(object_name, ""),
        "bindable": permission in bindable_ids,
    }


def _leaves(ids: Iterable[str], bindable_ids: set[str]) -> list[dict[str, Any]]:
    """把一组权限 id 投影成叶子列表。"""
    return [_leaf(item, bindable_ids) for item in ids]


def _candidate_ids(
    spec_permissions: Iterable[tuple[str, str]], bindings: list[dict[str, Any]]
) -> list[str]:
    """页面 / 组件可勾选的权限：注册表推荐 ∪ 任一范围已绑定。

    「所需权限」必须能补绑，所以不能只投影已经绑定的权限；但也不能把全部
    权限摊到每一个页面下——推荐集合是注册表给的合理起点，再并上已经绑过
    的（含租户覆盖时额外加的）权限。``permissionOptions`` 里剩下的可绑权限
    由 ``otherPermissions`` 兜住，不会丢。
    """
    ids = {permission_id(permission) for permission in spec_permissions}
    for binding in bindings:
        ids.update(binding["permissions"])
    return sorted(ids)


def _component_node(
    component: Any,
    spec_permissions: Iterable[tuple[str, str]],
    bindings: list[dict[str, Any]],
    bindable_ids: set[str],
) -> dict[str, Any]:
    """一个组件在权限树里的节点。"""
    return {
        "code": component.code,
        "label": component.label,
        "kind": component.kind,
        "required": _leaves(_global_permissions(bindings), bindable_ids),
        "permissions": _leaves(
            _candidate_ids(spec_permissions, bindings), bindable_ids
        ),
    }


def _page_node(
    definition: Any,
    components: list[Any],
    page_bindings: list[dict[str, Any]],
    component_bindings: dict[str, list[dict[str, Any]]],
    bindable_ids: set[str],
) -> dict[str, Any]:
    """一个页面在权限树里的节点（含它下面的组件）。"""
    spec = page_spec(definition.code)
    page_spec_permissions = list(spec.permissions) if spec is not None else []
    component_specs = (
        {item.code: item.permissions for item in spec.components}
        if spec is not None
        else {}
    )
    return {
        "code": definition.code,
        "title": definition.title,
        "route": definition.route_key,
        "critical": definition.code in CRITICAL_PAGES,
        "required": _leaves(_global_permissions(page_bindings), bindable_ids),
        "permissions": _leaves(
            _candidate_ids(page_spec_permissions, page_bindings), bindable_ids
        ),
        "components": [
            _component_node(
                component,
                component_specs.get(component.code, ()),
                component_bindings.get(f"{definition.code}/{component.code}", []),
                bindable_ids,
            )
            for component in components
        ],
    }


async def workspace_payload(db: Any, principal: Any) -> dict[str, Any]:
    """一次读齐「权限管理」页需要的全部数据。"""
    definitions = list(
        await db.scalars(
            sa.select(AdminPageDefinition).order_by(
                AdminPageDefinition.nav_order, AdminPageDefinition.code
            )
        )
    )
    components = list(
        await db.scalars(
            sa.select(AdminComponentDefinition).order_by(
                AdminComponentDefinition.page_code,
                AdminComponentDefinition.sort_order,
                AdminComponentDefinition.code,
            )
        )
    )
    page_statement = sa.select(AdminPagePermission)
    component_statement = sa.select(AdminComponentPermission)
    if not principal.is_platform_super_admin:
        page_statement = page_statement.where(
            sa.or_(
                AdminPagePermission.tenant_id.is_(None),
                AdminPagePermission.tenant_id == principal.tenant_id,
            )
        )
        component_statement = component_statement.where(
            sa.or_(
                AdminComponentPermission.tenant_id.is_(None),
                AdminComponentPermission.tenant_id == principal.tenant_id,
            )
        )
    page_rows = list(await db.scalars(page_statement))
    component_rows = list(await db.scalars(component_statement))
    page_bindings = _group_scopes(page_rows, lambda row: row.page_code)
    component_bindings = _group_scopes(
        component_rows, lambda row: f"{row.page_code}/{row.component_code}"
    )

    bindable = await bindable_permissions(db, principal)
    bindable_ids = {permission_id(item) for item in bindable}

    components_by_page: dict[str, list[Any]] = {}
    for row in components:
        components_by_page.setdefault(row.page_code, []).append(row)

    groups: dict[str, list[dict[str, Any]]] = {}
    covered: set[str] = set()
    for definition in definitions:
        node = _page_node(
            definition,
            components_by_page.get(definition.code, []),
            page_bindings.get(definition.code, []),
            component_bindings,
            bindable_ids,
        )
        covered.update(leaf["id"] for leaf in node["permissions"])
        covered.update(leaf["id"] for leaf in node["required"])
        for component in node["components"]:
            covered.update(leaf["id"] for leaf in component["permissions"])
            covered.update(leaf["id"] for leaf in component["required"])
        groups.setdefault(definition.nav_group or "Other", []).append(node)

    other = [
        permission_id(item) for item in bindable if permission_id(item) not in covered
    ]

    rules = await casbin_service.list_policies(
        db,
        tenant_id=(None if principal.is_platform_super_admin else principal.tenant_id),
    )
    summaries = role_summary_rows(
        rules, mapping_counts=await mapping_counts(db, principal)
    )
    domains = role_domains(summaries)
    return {
        "tree": [
            {"key": group, "label": group, "pages": pages}
            for group, pages in groups.items()
        ],
        "otherPermissions": _leaves(sorted(other), bindable_ids),
        "roles": [
            {
                "code": role.code,
                "domain": role.domain,
                "permissions": [permission_id(item) for item in role.permissions],
                "parents": list(role.parents),
                "memberCount": role.member_count,
                "mappingCount": role.mapping_count,
                "childCount": role.child_count,
                "builtin": role.builtin,
                "canDelete": role.can_delete,
            }
            for role in summaries
        ],
        "permissionOptions": permission_catalog(bindable),
        "tenantOptions": await available_tenants(
            db, principal, [*page_rows, *component_rows]
        ),
        "domains": domains,
        "rolesByDomain": {
            domain: sorted({role.code for role in summaries if role.domain == domain})
            for domain in domains
        },
        "bindings": {"pages": page_bindings, "components": component_bindings},
    }