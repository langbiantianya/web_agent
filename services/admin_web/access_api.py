"""访问控制 JSON API 的共享形状与校验（V4.10）。

页面权限、组件权限、角色与映射四组端点共用同一批判定：权限值解析、
权限目录投影与角色存在性校验。把它们放在一处，是为了**只有一份实现**——
四组端点各写一遍解析逻辑，迟早会出现不一致。

页面层下线后页面路由（``routes/access*.py``）已不存在；这里是唯一的实现：
``parse_permission_values`` 与 Casbin 判定都只此一份。
多租户已删除，权限绑定不再分作用域。
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from app.models.admin_control import CasbinRule, OAuthRoleMapping
from app.models.oauth import OAuthProvider
from services.admin_web.access_policy import (
    KNOWN_PERMISSIONS,
    PERMISSION_DESCRIPTIONS,
    PLATFORM_ONLY_PERMISSIONS,
    parse_permission_values,
    permission_id,
)
from services.admin_web.api_support import ApiError
from services.admin_web.rbac import casbin_service


def permission_catalog(
    permissions: list[tuple[str, str]],
) -> list[dict[str, str]]:
    """把权限集合投影成前端可直接渲染的目录。

    每个条目给 ``id``（``对象.操作``）、对象名、操作名与一句说明。前端用
    ``id`` 回传，用对象名分组渲染成矩阵。
    """
    return [
        {
            "id": permission_id(permission),
            "object": permission[0],
            "action": permission[1],
            "description": PERMISSION_DESCRIPTIONS.get(permission[0], ""),
        }
        for permission in sorted(permissions)
    ]


def parse_api_permissions(values: Any) -> list[tuple[str, str]]:
    """解析请求里的权限值列表。

    与 :func:`parse_permission_values` 共用同一份解析，区别只在失败时的形状：
    这里抛 :class:`ApiError`，让前端拿到稳定的机器码而不是一段 HTML。
    """
    if values is None:
        return []
    if not isinstance(values, list):
        raise ApiError(
            "invalid_input",
            "permissions 必须是数组",
            status_code=400,
            field_errors={"permissions": "invalid_type"},
        )
    try:
        return parse_permission_values([str(value) for value in values])
    except ValueError as exc:
        reason = str(exc)
        message = (
            "权限值格式不正确，应为 对象.操作"
            if reason == "invalid_permission"
            else "存在未知权限"
        )
        raise ApiError(
            "invalid_input",
            message,
            status_code=400,
            field_errors={"permissions": message},
        ) from exc


# ---------------------------------------------------------------------------
# 访问控制 JSON API 的共享判定
#
# 这些函数原先住在 ``routes/access*.py`` 里，页面与 API 各自 import 过去。
# Ludic 视图层下线后，它们就成了**只有 API 在用**的公共判定——所以搬到
# 这里，与权限目录投影放在一起。
# ---------------------------------------------------------------------------


async def may_bind_permissions(
    db, principal: Any, permissions: list[tuple[str, str]]
) -> bool:
    """非平台超管只能绑定自己拥有的普通权限。"""
    if principal.is_platform_super_admin:
        return True
    for object_name, action in permissions:
        if (object_name, action) not in KNOWN_PERMISSIONS:
            return False
        if object_name in {"oauth_provider", "platform_admin"}:
            return False
        if (object_name, action) in PLATFORM_ONLY_PERMISSIONS:
            return False
        if not await casbin_service.can(
            db,
            user_id=principal.user_id or "",
            object_name=object_name,
            action=action,
        ):
            return False
    return True


async def bindable_permissions(db, principal: Any) -> list[tuple[str, str]]:
    """列出当前管理员有权继续绑定的权限。"""
    if principal.is_platform_super_admin:
        return sorted(KNOWN_PERMISSIONS)
    return [
        permission
        for permission in sorted(KNOWN_PERMISSIONS)
        if await may_bind_permissions(db, principal, [permission])
    ]


async def mapping_provider(db, mapping: OAuthRoleMapping):
    """读取映射对应的供应商。"""
    return await db.get(OAuthProvider, mapping.provider_id)


async def available_role_codes(db, principal: Any) -> list[str]:
    """列出当前管理员可映射的 Casbin 角色代码。"""
    rules = await casbin_service.list_policies(db)
    return sorted(
        {
            (rule.v0 or "").removeprefix("role:")
            for rule in rules
            if rule.ptype == "p" and (rule.v0 or "").startswith("role:")
        }
    )


async def role_exists(db, role_code: str) -> bool:
    """判断角色是否至少有一条权限策略。

    策略不再分域名：角色定义一律落在 ``p`` 规则里，不再有域这一维。
    """
    return (
        await db.scalar(
            sa.select(CasbinRule.id).where(
                CasbinRule.ptype == "p",
                CasbinRule.v0 == f"role:{role_code}",
            )
        )
        is not None
    )


async def mapping_counts(db) -> dict[str, int]:
    """统计每个角色被多少条 OAuth 映射引用。"""
    statement = (
        sa.select(OAuthRoleMapping.role_code, sa.func.count())
        .join(OAuthProvider, OAuthProvider.id == OAuthRoleMapping.provider_id)
        .group_by(OAuthRoleMapping.role_code)
    )
    return {
        str(role_code): int(count)
        for role_code, count in (await db.execute(statement)).all()
    }
