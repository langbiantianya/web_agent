"""内置 admin 角色要能保存「权限管理」页的角色权限（V4.41）。

V4.18 合并后的「权限管理」页（``/admin/access``）页面本身要 ``admin_ui.manage``，
页内组件各要各的：角色列表 ``role_list`` 要 ``casbin.role_read``、角色权限树
``permission_tree`` 要 ``casbin.role_manage``、绑定树 ``binding_tree`` 要
``admin_ui.manage``。内置 ``role:admin`` 的默认策略（``DEFAULT_POLICIES``）里
少了 ``casbin`` 的 ``role_read`` / ``role_manage``，于是 SSO 登录、映射到
``admin`` 角色的管理员进得去页面，但一保存就 404——写端点
``authorize(write=True, component_code="permission_tree")`` 被
``can_show_component`` 挡住（``not_found`` / 「页面不可用」）。

这里钉住修复后的口径：默认 admin 持有这两条权限、能保存角色权限 / 建角色 /
改继承 / 删角色；同时不能把 ``casbin.role_manage`` 从自己身上去掉（否则下次
再保存又被锁在门外）。
"""

from __future__ import annotations

import uuid

import httpx

from tests.conftest import authenticate_admin


async def _admin_client() -> httpx.AsyncClient:
    """带 OAuth 管理员会话（角色就是内置 ``admin``，不是平台超管）的客户端。"""
    from services.admin_web.app import app as admin_asgi_app

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    await authenticate_admin(client, platform_super=False, roles=("admin",))
    return client


def _headers(client: httpx.AsyncClient) -> dict[str, str]:
    return {"x-csrf-token": client.headers["X-CSRF-Token"]}


async def test_default_admin_role_holds_casbin_role_permissions() -> None:
    """默认策略里 role:admin 必须带 casbin.role_read / casbin.role_manage。"""
    from app.core.admin_authz import DEFAULT_POLICIES

    admin_policies = {(obj, act) for sub, obj, act in DEFAULT_POLICIES if sub == "role:admin"}
    assert ("casbin", "role_read") in admin_policies
    assert ("casbin", "role_manage") in admin_policies
    # 原有的界面管理 / 映射管理不能被顶掉。
    assert ("admin_ui", "manage") in admin_policies
    assert ("casbin", "mapping_manage") in admin_policies


async def test_admin_can_save_role_permissions_and_manage_roles() -> None:
    """SSO 的 admin：可读工作区、可保存角色权限、可建角色 / 改继承 / 删角色。"""
    client = await _admin_client()
    code = f"role_{uuid.uuid4().hex[:8]}"
    try:
        workspace = await client.get("/admin/api/access/workspace")
        assert workspace.status_code == 200, workspace.text
        payload = workspace.json()
        bindable = {item["id"] for item in payload["permissionOptions"]}
        assert {"casbin.role_read", "casbin.role_manage"} <= bindable, (
            "admin 自己都绑不了的权限，权限树上会是灰的"
        )

        # 原样保存 viewer 的权限集：不再 404（修复前就是这一步失败）。
        roles = {role["code"]: role for role in payload["roles"]}
        saved = await client.put(
            "/admin/api/access/roles/viewer",
            headers=_headers(client),
            json={"permissions": roles["viewer"]["permissions"]},
        )
        assert saved.status_code == 200, saved.text

        # 改 admin 自己的权限集（原样带回 + 原有两个管理权限）：同样放行。
        own = set(roles["admin"]["permissions"]) | {"admin_ui.manage", "casbin.mapping_manage"}
        saved_admin = await client.put(
            "/admin/api/access/roles/admin",
            headers=_headers(client),
            json={"permissions": sorted(own)},
        )
        assert saved_admin.status_code == 200, saved_admin.text

        created = await client.post(
            "/admin/api/access/roles",
            headers=_headers(client),
            json={"code": code, "permissions": ["agent.read"]},
        )
        assert created.status_code == 201, created.text

        inherited = await client.put(
            f"/admin/api/access/roles/{code}/inheritance",
            headers=_headers(client),
            json={"parents": ["viewer"]},
        )
        assert inherited.status_code == 200, inherited.text

        deleted = await client.delete(
            f"/admin/api/access/roles/{code}", headers=_headers(client)
        )
        assert deleted.status_code == 200, deleted.text
    finally:
        await client.aclose()


async def test_admin_cannot_drop_own_casbin_role_manage() -> None:
    """admin 不能把 casbin.role_manage 从自己身上去掉——否则保存角色权限会自锁。"""
    client = await _admin_client()
    try:
        response = await client.put(
            "/admin/api/access/roles/admin",
            headers=_headers(client),
            json={"permissions": ["admin_ui.manage", "casbin.mapping_manage", "llm.write"]},
        )
        assert response.status_code == 400, response.text
        assert response.json()["code"] == "invalid_input"
    finally:
        await client.aclose()
