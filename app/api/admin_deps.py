"""管理面依赖：后台 Session、Casbin 判定与按资源划分的权限依赖。

这些依赖**只**被管理面路由使用（``app/api/routes/`` 下的 agent / llm_endpoint /
mcp / skill / tool_audit / workflow）。它们要读后台身份与授权表
（``admin_user`` / ``admin_session`` / ``casbin_rule`` /
``oauth_role_mapping`` / ``authz_policy_version``）。

之所以从 :mod:`app.api.deps` 里拆出来：客户端服务只需要**用户侧**依赖
（用户会话、CSRF、续传位置）。两者混在一个模块里，客户端进程 import 时就会
把后台鉴权代码一起拉进来——离「两边各自独立」只差一步。拆开后，客户端侧的
模块不再 import 任何后台身份代码。
"""

from __future__ import annotations

import hmac
from dataclasses import replace
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbSession, validate_origin
from app.config.settings import settings
from app.core.admin_auth import (
    AdminPrincipal,
    has_admin_session_cookie,
    request_csrf_cookie,
    resolve_admin_request,
    verify_admin_csrf,
)
from app.core.admin_authz import casbin_service
from app.core.errors import ForbiddenError, UnauthorizedError


async def admin_session(
    request: Request,
    db: DbSession,
    csrf_header: Annotated[
        str | None,
        Header(alias="X-CSRF-Token", description="后台 Session CSRF token"),
    ] = None,
    tenant_header: Annotated[
        str | None,
        Header(alias="X-Tenant-ID", description="平台超级管理员选择的租户"),
    ] = None,
) -> AdminPrincipal:
    """要求有效 OAuth 管理员或平台超级管理员 Session。"""
    principal = await resolve_admin_request(db, request)
    if principal is None:
        raise UnauthorizedError("请先登录独立管理后台")
    await db.commit()
    if principal.is_platform_super_admin:
        effective_tenant = (tenant_header or settings.auth_default_tenant).strip()
        if not effective_tenant:
            raise ForbiddenError("平台管理员必须指定租户")
        principal = replace(principal, tenant_id=effective_tenant)
    elif tenant_header and tenant_header != principal.tenant_id:
        raise ForbiddenError("OAuth 管理员不能跨租户操作")

    if request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
        validate_origin(request)
        # 管理后台和普通用户可能在同一个浏览器域内同时持有 Session。
        # 浏览器给后台 API 显式发送该头时，优先按后台 Session 校验，避免
        # 与普通用户写入共用 X-CSRF-Token 时互相覆盖。
        effective_csrf = request.headers.get("X-Admin-CSRF-Token") or csrf_header
        csrf_cookie = request_csrf_cookie(
            request, super_admin=principal.is_platform_super_admin
        )
        if (
            not csrf_cookie
            or not effective_csrf
            or not hmac.compare_digest(csrf_cookie, effective_csrf)
            or not await verify_admin_csrf(principal, effective_csrf)
        ):
            raise ForbiddenError("CSRF 校验失败")
    return principal


AdminDep = Annotated[AdminPrincipal, Depends(admin_session)]


async def optional_admin_session(
    request: Request,
    db: DbSession,
    tenant_header: Annotated[
        str | None,
        Header(alias="X-Tenant-ID", description="平台超级管理员选择的租户"),
    ] = None,
) -> AdminPrincipal | None:
    """可选后台身份；Cookie 存在但无效时仍返回 401。"""
    if not has_admin_session_cookie(request):
        return None
    principal = await resolve_admin_request(db, request)
    if principal is None:
        raise UnauthorizedError("后台会话无效或已过期")
    await db.commit()
    if principal.is_platform_super_admin:
        return replace(
            principal,
            tenant_id=(tenant_header or settings.auth_default_tenant).strip(),
        )
    if tenant_header and tenant_header != principal.tenant_id:
        raise ForbiddenError("OAuth 管理员不能跨租户读取")
    return principal


OptionalAdminDep = Annotated[
    AdminPrincipal | None,
    Depends(optional_admin_session),
]


def permission_dependency(object_name: str, action: str):
    """构造一个 Casbin object/action 权限依赖。"""

    async def dependency(
        db: DbSession,
        principal: AdminDep,
    ) -> AdminPrincipal:
        """平台超级管理员直接放行，OAuth 管理员执行 Casbin。"""
        if principal.is_platform_super_admin:
            return principal
        if not await casbin_service.can(
            db,
            user_id=principal.user_id or "",
            tenant_id=principal.tenant_id or settings.auth_default_tenant,
            object_name=object_name,
            action=action,
        ):
            raise ForbiddenError(
                f"缺少权限 {object_name}.{action}"
            )
        return principal

    return dependency


WorkflowReadDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("workflow", "read"))
]
WorkflowWriteDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("workflow", "write"))
]
AgentReadDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("agent", "read"))
]
AgentWriteDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("agent", "write"))
]
SkillReadDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("skill", "read"))
]
SkillWriteDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("skill", "write"))
]
McpReadDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("mcp", "read"))
]
McpWriteDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("mcp", "write"))
]
McpRefreshDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("mcp", "refresh"))
]
LlmReadDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("llm", "read"))
]
LlmWriteDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("llm", "write"))
]
AuditReadDep = Annotated[
    AdminPrincipal, Depends(permission_dependency("audit", "read"))
]
OAuthProviderReadDep = Annotated[
    AdminPrincipal,
    Depends(permission_dependency("oauth_provider", "read")),
]
OAuthProviderManageDep = Annotated[
    AdminPrincipal,
    Depends(permission_dependency("oauth_provider", "manage")),
]


__all__ = [
    "AdminDep",
    "OptionalAdminDep",
    "admin_session",
    "optional_admin_session",
    "permission_dependency",
    "AgentReadDep",
    "AgentWriteDep",
    "AuditReadDep",
    "LlmReadDep",
    "LlmWriteDep",
    "McpReadDep",
    "McpRefreshDep",
    "McpWriteDep",
    "OAuthProviderManageDep",
    "OAuthProviderReadDep",
    "SkillReadDep",
    "SkillWriteDep",
    "WorkflowReadDep",
    "WorkflowWriteDep",
]
