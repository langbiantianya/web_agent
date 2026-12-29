"""审查 I11：角色继承的唯一事实来源是运行时的 Casbin ``g`` 规则。

原先内置角色的继承写死在 ``ROLE_IMPLICATION`` 里，登录同步
（``CasbinService.replace_user_roles``）会把蕴含结果额外补写成用户**直接
持有**的角色。管理员撤掉继承后，下一次 OAuth 登录又把它补回来——撤权
彻底失效。

这里锁住三件事：

1. 默认继承以 ``g`` 规则播种在数据库里（新库也能拿到内置层级）；
2. 撤掉继承后，Casbin 判定立即拒绝；
3. 同一个用户**再次 OAuth 登录**之后，撤掉的继承不会复活。
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa

from app.core.admin_authz import DEFAULT_ROLE_INHERITANCE
from app.models.admin_control import CasbinRule, OAuthRoleMapping
from app.models.oauth import OAuthProvider
from services.admin_web.db import AdminSessionLocal
from services.admin_web.oauth_admin import sync_oauth_admin
from services.admin_web.rbac import casbin_service
from services.admin_web.registry import seed_registry


async def _provider_with_mapping(*, external_value: str, role_code: str) -> int:
    """建一个可后台登录的 provider，并把外部组映射到指定角色。"""
    tag = uuid.uuid4().hex[:8]
    async with AdminSessionLocal() as db:
        await seed_registry(db)
        provider = OAuthProvider(
            code=f"idp-{tag}",
            display_name="Inheritance Test IdP",
            issuer=f"https://inherit-{tag}.example",
            client_id=f"client-{tag}",
            role_claim="groups",
            role_claim_required=1,
            role_sync_max_age_seconds=1800,
            auto_create=1,
            admin_login_enabled=1,
            enabled=1,
        )
        db.add(provider)
        await db.flush()
        db.add(
            OAuthRoleMapping(
                provider_id=provider.id,
                claim_name="groups",
                external_value=external_value,
                role_code=role_code,
                enabled=1,
            )
        )
        await db.commit()
        return provider.id


async def _login(provider_id: int, *, subject: str, group: str):
    """走一遍 OAuth 后台管理员同步（与登录回调同一入口）。"""
    async with AdminSessionLocal() as db:
        provider = await db.get(OAuthProvider, provider_id)
        assert provider is not None
        admin = await sync_oauth_admin(
            db,
            provider,
            {
                "sub": subject,
                "preferred_username": f"user-{uuid.uuid4().hex[:6]}",
                "groups": [group],
            },
        )
        assert admin is not None
        return admin.user_id


async def _user_roles(user_id: str) -> list[str]:
    """读回某用户直接持有的角色（不含继承展开）。"""
    async with AdminSessionLocal() as db:
        rows = await db.scalars(
            sa.select(CasbinRule).where(
                CasbinRule.ptype == "g",
                CasbinRule.v0 == f"user:{user_id}",
            )
        )
        return sorted((row.v1 or "").removeprefix("role:") for row in rows)


async def _can_read_admin(user_id: str) -> bool:
    """viewer 的 ``admin.read`` 权限——只有继承链还在时才为真。"""
    async with AdminSessionLocal() as db:
        return await casbin_service.can(
            db,
            user_id=user_id,
            object_name="admin",
            action="read",
        )


async def test_default_inheritance_is_seeded_as_casbin_rules() -> None:
    """新库初始化就把内置继承写成 ``g`` 规则，而不是靠 Python 展开。"""
    async with AdminSessionLocal() as db:
        await seed_registry(db)
        rows = await db.scalars(
            sa.select(CasbinRule).where(
                CasbinRule.ptype == "g",
                CasbinRule.v0.like("role:%"),
            )
        )
        pairs = {
            (
                (row.v0 or "").removeprefix("role:"),
                (row.v1 or "").removeprefix("role:"),
            )
            for row in rows
        }
    assert set(DEFAULT_ROLE_INHERITANCE) <= pairs


async def test_revoked_inheritance_stays_revoked_after_next_login() -> None:
    """撤掉继承 → 判定立即拒绝 → 再次登录也不会被补回来。"""
    provider_id = await _provider_with_mapping(
        external_value="ops", role_code="admin"
    )
    subject = f"sub-{uuid.uuid4().hex[:8]}"
    user_id = await _login(provider_id, subject=subject, group="ops")

    # 只写了直接角色，没有把继承结果摊平成直接持有的角色。
    assert await _user_roles(user_id) == ["admin"]
    # 继承链在，admin 通过 operator → viewer 拿到 admin.read。
    assert await _can_read_admin(user_id) is True

    # 管理员撤掉 admin 的继承（等价于 PUT .../inheritance {"parents": []}）。
    async with AdminSessionLocal() as db:
        await db.execute(
            sa.delete(CasbinRule).where(
                CasbinRule.ptype == "g",
                CasbinRule.v0 == "role:admin",
            )
        )
        await casbin_service.bump_version(db)
        await db.commit()
    assert await _can_read_admin(user_id) is False

    # 下一次 OAuth 登录：replace_user_roles 只写直接角色，不能复活继承。
    await _login(provider_id, subject=subject, group="ops")
    assert await _user_roles(user_id) == ["admin"]
    assert await _can_read_admin(user_id) is False


async def test_inheritance_still_grants_permissions_when_not_revoked() -> None:
    """反过来也要成立：没撤继承时，operator 依然继承 viewer 的读权限。"""
    provider_id = await _provider_with_mapping(
        external_value="devs", role_code="operator"
    )
    user_id = await _login(
        provider_id, subject=f"sub-{uuid.uuid4().hex[:8]}", group="devs"
    )
    assert await _can_read_admin(user_id) is True
    async with AdminSessionLocal() as db:
        assert await casbin_service.can(
            db,
            user_id=user_id,
            object_name="workflow",
            action="write",
        )


async def test_can_without_tenant(db) -> None:
    """策略判定不再需要租户：角色 + 对象 + 操作即可。"""
    from app.core.admin_authz import casbin_service

    await casbin_service.seed_defaults(db)
    await casbin_service.replace_user_roles(db, user_id="u1", role_codes=["viewer"])

    assert await casbin_service.can(db, user_id="u1", object_name="agent", action="read") is True
    assert await casbin_service.can(db, user_id="u1", object_name="agent", action="write") is False
