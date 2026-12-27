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

## 租户范围也在这里（审查 I13）

「这次请求作用在哪个租户上」与「这个人能不能访问这份资源」是同一层的判定。
过去它散在三处且互相矛盾：访问控制域允许平台超管切租户、资源域把超管锁死在
默认租户、遗留 FastAPI 层又按 ``X-Tenant-ID`` 头另算一套。现在统一收口到
:func:`resolve_tenant_scope`——三个域共用一份语义：

- 平台超级管理员可指定任意合法租户（缺省是默认租户；访问控制域可用
  ``allow_global`` 表示「全局绑定」）；
- 租户管理员只能用自己租户，显式指定别的租户一律拒绝。
"""

from __future__ import annotations

import re

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import settings
from app.core.admin_auth import AdminPrincipal
from app.core.admin_authz import casbin_service
from app.models.admin_control import (
    AdminComponentDefinition,
    AdminComponentPermission,
    AdminPageDefinition,
    AdminPagePermission,
)

#: 合法租户标识（与 ``services.admin_web.access_policy.TENANT_ID_RE`` 同源；
#: 判定入口在 core，管理面无法反向被 core import，所以正则定义在这里）。
TENANT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")


class TenantScopeError(Exception):
    """租户范围解析失败：请求写错了（400）或被拒绝（403）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        field: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.field = field


def default_tenant() -> str:
    """未指定租户时的默认值。"""
    return settings.auth_default_tenant or "default"


def resolve_tenant_scope(
    principal: AdminPrincipal,
    raw: object = None,
    *,
    allow_global: bool = False,
) -> str | None:
    """**唯一**的租户范围解析（审查 I13）。

    管理面的角色、页面权限、Agent、技能、MCP、OAuth 供应商等所有域都走这里，
    不再各写一套：

    - 平台超级管理员：可指定任意合法租户；没指定时，``allow_global=True``
      （访问控制域，表示「全局绑定」）得到 ``None``，否则落到默认租户；
    - 租户管理员：只能用自己所属租户；显式指定别的租户一律拒绝（403）。

    解析失败抛 :class:`TenantScopeError`，由各调用层翻译成自己的错误形状
    （JSON API 的 ``ApiError``、遗留 FastAPI 的 ``ForbiddenError``）。
    """
    text = str(raw or "").strip()
    if principal.is_platform_super_admin:
        if not text:
            return None if allow_global else default_tenant()
        if not TENANT_ID_RE.fullmatch(text):
            raise TenantScopeError(
                "invalid_input", "租户标识不合法", status_code=400, field="tenantId"
            )
        return text
    if not principal.tenant_id:
        if allow_global:
            raise TenantScopeError(
                "forbidden", "当前管理员没有租户范围", status_code=403
            )
        return default_tenant()
    if text and text != principal.tenant_id:
        raise TenantScopeError(
            "forbidden", "不能操作其他租户的资源", status_code=403, field="tenantId"
        )
    return principal.tenant_id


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
    "TENANT_ID_RE",
    "TenantScopeError",
    "can_access_page",
    "can_access_resource",
    "can_show_component",
    "default_tenant",
    "resolve_tenant_scope",
]
