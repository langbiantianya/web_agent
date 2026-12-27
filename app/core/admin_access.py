"""管理面资源访问的**唯一**判定入口。

## 为什么在这里

管理面有**两套** API：迁移后的 JSON API（``/admin/api/*``，SvelteKit 用）与
遗留的 FastAPI API（``/api/*``，历史路径）。两套路由的鉴权写法不同——一个用
请求内判定，一个用 FastAPI 依赖——但**「这个人能不能读 / 能不能写这份管理面
资源」是同一个问题**，必须有同一个答案。

所以判定逻辑收在这里，两边都调它：

- :func:`can_access_page` —— 页面可见性（页面在不在、启用没有、权限够不够）；
- :func:`can_show_component` —— 页面内组件的可见性；
- :func:`can_access_resource` —— **读写一视同仁**的总入口。

## 读写为什么分开判

组件的绑定权限是按「读」还是「写」配的：Agent 列表归 ``agent_table``
（``agent.read``），Agent 编辑器归 ``agent_editor``（``agent.write``）。读端点
若也去查组件，就会拿写权限当读权限用——只读角色反而什么都读不到。

于是：**读 = 页面可见性**；**写 = 页面可见性 + 组件可见性**。页面看得见不代表
改得动。

## 为什么放在 core 而不是 admin_web

``app/`` 是客户端服务，``services/admin_web/`` 是管理服务；两者互相不 import。
判定入口被两边都要用，所以放在 ``app/core/``——两边都能 import 它，又不引入
``app → services`` 的反向依赖。页面 / 组件的**注册表**（哪些页面存在、默认绑
什么权限）仍在 ``services/admin_web/registry.py``，它把这里的判定函数原样转出。
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.admin_auth import AdminPrincipal
from app.core.admin_authz import casbin_service
from app.models.admin_control import (
    AdminComponentDefinition,
    AdminComponentPermission,
    AdminPageDefinition,
    AdminPagePermission,
)


async def _effective_page_permissions(
    db: AsyncSession, *, page_code: str, tenant_id: str | None
) -> list[tuple[str, str]]:
    """读取 tenant override，缺失时回退全局绑定。"""
    if tenant_id:
        rows = list(
            await db.scalars(
                sa.select(AdminPagePermission).where(
                    AdminPagePermission.page_code == page_code,
                    AdminPagePermission.tenant_id == tenant_id,
                )
            )
        )
        if rows:
            return [(row.object_name, row.action_name) for row in rows]
    rows = list(
        await db.scalars(
            sa.select(AdminPagePermission).where(
                AdminPagePermission.page_code == page_code,
                AdminPagePermission.tenant_id.is_(None),
            )
        )
    )
    return [(row.object_name, row.action_name) for row in rows]


async def _effective_component_permissions(
    db: AsyncSession,
    *,
    page_code: str,
    component_code: str,
    tenant_id: str | None,
) -> list[tuple[str, str]]:
    """读取组件 tenant override，缺失时回退全局。"""
    if tenant_id:
        rows = list(
            await db.scalars(
                sa.select(AdminComponentPermission).where(
                    AdminComponentPermission.page_code == page_code,
                    AdminComponentPermission.component_code == component_code,
                    AdminComponentPermission.tenant_id == tenant_id,
                )
            )
        )
        if rows:
            return [(row.object_name, row.action_name) for row in rows]
    rows = list(
        await db.scalars(
            sa.select(AdminComponentPermission).where(
                AdminComponentPermission.page_code == page_code,
                AdminComponentPermission.component_code == component_code,
                AdminComponentPermission.tenant_id.is_(None),
            )
        )
    )
    return [(row.object_name, row.action_name) for row in rows]


async def _permissions_allow(
    db: AsyncSession,
    principal: AdminPrincipal,
    permissions: list[tuple[str, str]],
    access_mode: str,
) -> bool:
    """按 all/any 规则检查权限；平台超级管理员直接允许。"""
    if principal.is_platform_super_admin:
        return True
    if not permissions:
        return False
    checks = [
        await casbin_service.can(
            db,
            user_id=principal.user_id or "",
            tenant_id=principal.tenant_id or "default",
            object_name=object_name,
            action=action,
        )
        for object_name, action in permissions
    ]
    return all(checks) if access_mode == "all" else any(checks)


async def can_access_page(
    db: AsyncSession, principal: AdminPrincipal, code: str
) -> bool:
    """检查页面权限。"""
    definition = await db.get(AdminPageDefinition, code)
    if definition is None or not definition.enabled:
        return False
    permissions = await _effective_page_permissions(
        db, page_code=code, tenant_id=principal.tenant_id
    )
    return await _permissions_allow(
        db, principal, permissions, definition.access_mode
    )


async def can_show_component(
    db: AsyncSession, principal: AdminPrincipal, page_code: str, component_code: str
) -> bool:
    """检查页面内组件显示权限。"""
    definition = await db.get(
        AdminComponentDefinition, (page_code, component_code)
    )
    if definition is None or not definition.enabled:
        return False
    permissions = await _effective_component_permissions(
        db,
        page_code=page_code,
        component_code=component_code,
        tenant_id=principal.tenant_id,
    )
    return await _permissions_allow(
        db, principal, permissions, definition.access_mode
    )


async def can_access_resource(
    db: AsyncSession,
    principal: AdminPrincipal,
    *,
    page_code: str,
    component_code: str = "",
    write: bool = False,
) -> bool:
    """管理面资源访问的**唯一**判定入口。

    - **读**路径只看页面可见性（:func:`can_access_page`）：能看见这个页面，
      才配读它的数据；
    - **写**路径再加组件可见性：页面看得见不代表改得动。

    ``page_code`` 为空表示「权限要等知道资源类型之后才能判定」（撤销删除就是
    那样：先看快照是什么资源，再决定按哪张表的写权限放行），此时不做判定。
    """
    if not page_code:
        return True
    if not await can_access_page(db, principal, page_code):
        return False
    if not write:
        return True
    return await can_show_component(db, principal, page_code, component_code)


__all__ = [
    "can_access_page",
    "can_access_resource",
    "can_show_component",
]
