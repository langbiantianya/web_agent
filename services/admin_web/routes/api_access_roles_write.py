"""Casbin 角色写操作的 JSON API（V4.10，V4.20 去掉域名）。

覆盖角色创建、权限替换、继承替换与删除。判定沿用页面层时代的同一套规则：
角色码正则、循环继承检测与「被引用就不能删」。

**角色不分域名**（V4.20）：权限管理页不再让管理员挑域名，角色一律是全局
角色——策略统一写在 ``ROLE_DOMAIN``（Casbin 的 ``tenant:*`` 域，经 keyMatch2
匹配任意租户，内置角色一直如此）。请求体里即使带了 ``domain`` 也会被忽略：
它不再是可配置项，留着只会让人以为还能按域名分权。

请求体是 JSON，失败返回 ``{"code": ..., "message": ...}``。
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from ludic.web import Request

from app.models.admin_control import CasbinRule, OAuthRoleMapping
from app.models.oauth import OAuthProvider
from services.admin_web.access_api import (
    may_bind_permissions,
    parse_api_permissions,
    role_exists,
)
from services.admin_web.access_policy import (
    BUILTIN_ROLES,
    ROLE_CODE_RE,
    ROLE_DOMAIN,
    creates_role_cycle,
    permission_id,
)
from services.admin_web.api_support import (
    ApiError,
    api_route,
    authorize,
    json_response,
    read_json_body,
)
from services.admin_web.audit import audit_principal_action
from services.admin_web.rbac import casbin_service

PAGE_CODE = "access"
COMPONENT_CODE = "permission_tree"


def register(app: Any) -> None:
    """把角色写操作的 JSON API 挂到 app 上。"""

    @app.post("/admin/api/access/roles")
    @api_route
    async def api_access_roles_create(request: Request):
        """创建带初始权限集的新角色。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            role_code = str(body.get("code") or "").strip()
            if not ROLE_CODE_RE.fullmatch(role_code):
                raise ApiError("invalid_input", "角色编码不合法", status_code=400)
            permissions = parse_api_permissions(body.get("permissions"))
            if not permissions:
                raise ApiError("invalid_input", "角色至少要有一项权限", status_code=400)
            if not await may_bind_permissions(db, principal, permissions):
                raise ApiError(
                    "invalid_input", "不能绑定超出自身范围的权限", status_code=400
                )
            if await role_exists(db, role_code):
                raise ApiError("duplicate", "角色已存在", status_code=409)
            for object_name, action in permissions:
                db.add(
                    CasbinRule(
                        ptype="p",
                        v0=f"role:{role_code}",
                        v1=ROLE_DOMAIN,
                        v2=object_name,
                        v3=action,
                    )
                )
            await casbin_service.bump_version(db)
            await audit_principal_action(
                db,
                principal,
                action="casbin.role.create",
                target_type="casbin_role",
                target_id=role_code,
                detail={"permissions": [permission_id(p) for p in permissions]},
            )
            await db.commit()
            return json_response(
                {
                    "item": {
                        "code": role_code,
                        "permissions": [permission_id(p) for p in permissions],
                        "parents": [],
                    }
                },
                status_code=201,
            )
        finally:
            await db.close()

    @app.put("/admin/api/access/roles/{role_code}")
    @api_route
    async def api_access_roles_update(role_code: str, request: Request):
        """原子替换一个角色的权限集合。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            permissions = parse_api_permissions(body.get("permissions"))
            if not await role_exists(db, role_code):
                raise ApiError("not_found", "角色不存在", status_code=404)
            if not permissions:
                raise ApiError("invalid_input", "角色至少要有一项权限", status_code=400)
            if not await may_bind_permissions(db, principal, permissions):
                raise ApiError(
                    "invalid_input", "不能绑定超出自身范围的权限", status_code=400
                )
            if role_code == "tenant_admin" and not {
                ("admin_ui", "manage"),
                ("casbin", "mapping_manage"),
            }.issubset(permissions):
                raise ApiError(
                    "invalid_input",
                    "租户管理员必须保留界面管理与映射管理权限",
                    status_code=400,
                )
            current = list(
                await db.scalars(
                    sa.select(CasbinRule).where(
                        CasbinRule.ptype == "p",
                        CasbinRule.v0 == f"role:{role_code}",
                        CasbinRule.v1 == ROLE_DOMAIN,
                    )
                )
            )
            wanted = {(rule.v2 or "", rule.v3 or "") for rule in current}
            if set(permissions) != wanted:
                await db.execute(
                    sa.delete(CasbinRule).where(
                        CasbinRule.ptype == "p",
                        CasbinRule.v0 == f"role:{role_code}",
                        CasbinRule.v1 == ROLE_DOMAIN,
                    )
                )
                for object_name, action in permissions:
                    db.add(
                        CasbinRule(
                            ptype="p",
                            v0=f"role:{role_code}",
                            v1=ROLE_DOMAIN,
                            v2=object_name,
                            v3=action,
                        )
                    )
                await casbin_service.bump_version(db)
                await audit_principal_action(
                    db,
                    principal,
                    action="casbin.role.permissions.update",
                    target_type="casbin_role",
                    target_id=role_code,
                    detail={
                        "before": sorted(permission_id(p) for p in wanted),
                        "after": sorted(permission_id(p) for p in permissions),
                    },
                )
                await db.commit()
            return json_response(
                {
                    "item": {
                        "code": role_code,
                        "permissions": [permission_id(p) for p in permissions],
                    }
                }
            )
        finally:
            await db.close()

    @app.put("/admin/api/access/roles/{role_code}/inheritance")
    @api_route
    async def api_access_roles_inheritance(role_code: str, request: Request):
        """替换角色的父角色，并拒绝未知角色和循环继承。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            if not await role_exists(db, role_code):
                raise ApiError("not_found", "角色不存在", status_code=404)
            raw_parents = body.get("parents") or []
            if not isinstance(raw_parents, list):
                raise ApiError("invalid_input", "parents 必须是数组", status_code=400)
            parents = sorted({str(value).strip() for value in raw_parents if str(value).strip()})
            if role_code in parents or any(
                not ROLE_CODE_RE.fullmatch(parent) for parent in parents
            ):
                raise ApiError("invalid_input", "父角色不合法", status_code=400)
            for parent in parents:
                if not await role_exists(db, parent):
                    raise ApiError("invalid_input", "父角色不存在", status_code=400)
            all_role_rules = list(
                await db.scalars(
                    sa.select(CasbinRule).where(
                        CasbinRule.ptype == "g",
                        CasbinRule.v0.like("role:%"),
                    )
                )
            )
            if creates_role_cycle(role_code, parents, all_role_rules):
                raise ApiError("invalid_input", "继承关系不能形成环", status_code=400)
            await db.execute(
                sa.delete(CasbinRule).where(
                    CasbinRule.ptype == "g",
                    CasbinRule.v0 == f"role:{role_code}",
                    CasbinRule.v2 == ROLE_DOMAIN,
                )
            )
            for parent in parents:
                db.add(
                    CasbinRule(
                        ptype="g",
                        v0=f"role:{role_code}",
                        v1=f"role:{parent}",
                        v2=ROLE_DOMAIN,
                    )
                )
            await casbin_service.bump_version(db)
            await audit_principal_action(
                db,
                principal,
                action="casbin.role.inheritance.update",
                target_type="casbin_role",
                target_id=role_code,
                detail={"parents": parents},
            )
            await db.commit()
            return json_response(
                {
                    "item": {
                        "code": role_code,
                        "parents": parents,
                    }
                }
            )
        finally:
            await db.close()

    @app.delete("/admin/api/access/roles/{role_code}")
    @api_route
    async def api_access_roles_delete(role_code: str, request: Request):
        """删除未被映射、成员或子角色引用的自定义角色。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            if role_code in BUILTIN_ROLES:
                raise ApiError("in_use", "内置角色不可删除", status_code=409)
            if not await role_exists(db, role_code):
                raise ApiError("not_found", "角色不存在", status_code=404)
            # 成员（user → role）记在租户域里，所以引用计数不分域，按角色全量数。
            references = await db.scalar(
                sa.select(sa.func.count())
                .select_from(CasbinRule)
                .where(
                    CasbinRule.ptype == "g",
                    CasbinRule.v1 == f"role:{role_code}",
                )
            )
            mapping_statement = (
                sa.select(sa.func.count())
                .select_from(OAuthRoleMapping)
                .join(
                    OAuthProvider,
                    OAuthProvider.id == OAuthRoleMapping.provider_id,
                )
                .where(OAuthRoleMapping.role_code == role_code)
            )
            if not principal.is_platform_super_admin:
                mapping_statement = mapping_statement.where(
                    OAuthProvider.tenant_id == principal.tenant_id
                )
            mapping_count = await db.scalar(mapping_statement)
            if references or mapping_count:
                raise ApiError("in_use", "角色仍被引用，不能删除", status_code=409)
            await db.execute(
                sa.delete(CasbinRule).where(
                    sa.or_(
                        sa.and_(
                            CasbinRule.ptype == "p",
                            CasbinRule.v0 == f"role:{role_code}",
                            CasbinRule.v1 == ROLE_DOMAIN,
                        ),
                        sa.and_(
                            CasbinRule.ptype == "g",
                            CasbinRule.v0 == f"role:{role_code}",
                            CasbinRule.v2 == ROLE_DOMAIN,
                        ),
                    )
                )
            )
            await casbin_service.bump_version(db)
            await audit_principal_action(
                db,
                principal,
                action="casbin.role.delete",
                target_type="casbin_role",
                target_id=role_code,
            )
            await db.commit()
            return json_response({"item": {"code": role_code}})
        finally:
            await db.close()