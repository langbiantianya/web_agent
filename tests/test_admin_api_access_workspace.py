"""管理面 JSON API —— 合并后的「权限管理」工作区（V4.18）。

V4.18 把「页面权限」「组件权限」「角色与权限」三页合成一张「角色 × 权限树」：
``GET /admin/api/access/workspace`` 一次取齐角色、权限树与绑定，
``PUT /admin/api/access/bindings`` 整树保存页面 / 组件的「所需权限」。
这里钉住：投影形状、整树保存与清空回落、先全量校验再写库、越权绑定被拒。
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from services.admin_web.accounts import create_super_admin_session
from services.admin_web.db import AdminSessionLocal
from services.admin_web.notifications import DeliveryResult
from services.admin_web.registry import seed_registry
from services.admin_web.security import super_csrf_cookie_name, super_session_cookie_name
from tests.conftest import authenticate_admin


def _password_sender():
    """构造总是成功的测试通知器。"""

    async def send(*, username, email, phone, password):
        """报告通知已送达。"""
        return DeliveryResult(email_status="sent", sms_status="skipped")

    return send


async def _client() -> httpx.AsyncClient:
    """建立带平台超级管理员会话的 ASGI 客户端。"""
    from services.admin_web.accounts import create_super_admin_account
    from services.admin_web.app import app as admin_asgi_app

    tag = uuid.uuid4().hex[:8]
    async with AdminSessionLocal() as db:
        await seed_registry(db)
        account, _ = await create_super_admin_account(
            db,
            username=f"ws_{tag}",
            email=f"ws-{tag}@example.com",
            phone=None,
            owner=False,
            password_sender=_password_sender(),
        )
        token, csrf = await create_super_admin_session(db, account)
        await db.commit()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    client.cookies.set(super_session_cookie_name(), token)
    client.cookies.set(super_csrf_cookie_name(), csrf)
    return client


def _headers(client: httpx.AsyncClient) -> dict[str, str]:
    """取 CSRF 头。"""
    return {"x-csrf-token": client.cookies.get(super_csrf_cookie_name()) or ""}


def _page(payload: dict[str, Any], code: str) -> dict[str, Any]:
    """按页面 code 在权限树里找页面节点。"""
    for group in payload["tree"]:
        for page in group["pages"]:
            if page["code"] == code:
                return page
    raise AssertionError(f"权限树里找不到页面 {code}")


async def test_workspace_projects_tree_roles_and_bindings() -> None:
    """一次取齐：四层权限树（分组 → 页面 → 组件 → 叶子）、角色、绑定与目录。"""
    client = await _client()
    try:
        response = await client.get("/admin/api/access/workspace")
        assert response.status_code == 200, response.text
        payload = response.json()

        groups = payload["tree"]
        assert groups, "权限树不能为空"
        assert len({group["key"] for group in groups}) == len(groups), "分组 key 不能重复"

        page = _page(payload, "access")
        assert page["critical"] is True
        assert "admin_ui.manage" in {leaf["id"] for leaf in page["required"]}
        assert "admin_ui.manage" in {leaf["id"] for leaf in page["permissions"]}
        component = next(
            item for item in page["components"] if item["code"] == "permission_tree"
        )
        assert "casbin.role_manage" in {leaf["id"] for leaf in component["required"]}
        assert "casbin.role_manage" in {leaf["id"] for leaf in component["permissions"]}

        # 叶子上的 bindable 与保存判定同源（permissionOptions）。
        bindable_ids = {item["id"] for item in payload["permissionOptions"]}
        for group in groups:
            for tree_page in group["pages"]:
                for leaf in tree_page["required"] + tree_page["permissions"]:
                    assert leaf["bindable"] is (leaf["id"] in bindable_ids)
                for tree_component in tree_page["components"]:
                    for leaf in tree_component["required"] + tree_component["permissions"]:
                        assert leaf["bindable"] is (leaf["id"] in bindable_ids)

        # 没被任何页面 / 组件要求的可绑权限进「其他权限」，不能在角色树上消失。
        other_ids = {leaf["id"] for leaf in payload["otherPermissions"]}
        assert "admin_user.read" in other_ids
        assert other_ids <= bindable_ids

        assert payload["roles"], "角色列表不能为空"
        role = payload["roles"][0]
        assert {"code", "permissions", "parents", "canDelete"} <= set(role)
        assert "pages" in payload["bindings"] and "components" in payload["bindings"]
        # V4.20：角色不分域名——载荷里不再有 domain / domains / rolesByDomain。
        assert "domain" not in role
        assert "domains" not in payload and "rolesByDomain" not in payload
    finally:
        await client.aclose()


async def test_workspace_bindings_save_tree_and_clear_page() -> None:
    """整树保存页面 / 组件所需权限；某页传空数组 = 清空该页绑定。"""
    client = await _client()
    try:
        saved = await client.put(
            "/admin/api/access/bindings",
            headers=_headers(client),
            json={
                "pages": {"skills": ["skill.read"]},
                "components": {"skills/skill_editor": ["skill.write"]},
            },
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()["saved"]
        assert body["pages"] == {"skills": ["skill.read"]}
        assert body["components"] == {"skills/skill_editor": ["skill.write"]}

        payload = (await client.get("/admin/api/access/workspace")).json()
        page = _page(payload, "skills")
        assert {leaf["id"] for leaf in page["required"]} == {"skill.read"}
        component = next(
            item for item in page["components"] if item["code"] == "skill_editor"
        )
        assert {leaf["id"] for leaf in component["required"]} == {"skill.write"}

        cleared = await client.put(
            "/admin/api/access/bindings",
            headers=_headers(client),
            json={"pages": {"skills": []}},
        )
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["saved"]["pages"] == {"skills": []}

        payload = (await client.get("/admin/api/access/workspace")).json()
        page = _page(payload, "skills")
        assert page["required"] == []
        # 组件绑定不受清空页面影响。
        assert payload["bindings"]["components"]["skills/skill_editor"] == [
            {"permissions": ["skill.write"]}
        ]
    finally:
        await client.aclose()


async def test_workspace_bindings_validate_everything_before_writing() -> None:
    """关键页面不能清空、未知组件 404、缺 CSRF 403；失败的批次整批不落地。"""
    client = await _client()
    try:
        before = (await client.get("/admin/api/access/workspace")).json()

        critical = await client.put(
            "/admin/api/access/bindings",
            headers=_headers(client),
            json={"pages": {"dashboard": []}},
        )
        assert critical.status_code == 400, critical.text
        assert critical.json()["code"] == "invalid_input"

        mixed = await client.put(
            "/admin/api/access/bindings",
            headers=_headers(client),
            json={
                "pages": {"mcp": ["mcp.read"]},
                "components": {"mcp/not_a_component": []},
            },
        )
        assert mixed.status_code == 404, mixed.text
        after = (await client.get("/admin/api/access/workspace")).json()
        assert _page(after, "mcp")["required"] == _page(before, "mcp")["required"]

        without_csrf = await client.put(
            "/admin/api/access/bindings",
            json={"pages": {"skills": ["skill.read"]}},
        )
        assert without_csrf.status_code == 403, without_csrf.text
        assert without_csrf.json()["code"] == "invalid_csrf"

        empty = await client.put(
            "/admin/api/access/bindings", headers=_headers(client), json={}
        )
        assert empty.status_code == 400, empty.text

        bad_shape = await client.put(
            "/admin/api/access/bindings",
            headers=_headers(client),
            json={"pages": {"skills": "skill.read"}},
        )
        assert bad_shape.status_code == 400, bad_shape.text

        unknown = await client.put(
            "/admin/api/access/bindings",
            headers=_headers(client),
            json={"pages": {"skills": ["nope.read"]}},
        )
        assert unknown.status_code == 400, unknown.text
    finally:
        await client.aclose()


async def test_workspace_blocks_unknown_and_out_of_scope_bindings_for_admin() -> None:
    """管理员能读工作区，但未知权限 400、超出自身范围的权限 403。"""
    from services.admin_web.app import app as admin_asgi_app

    async with AdminSessionLocal() as db:
        await seed_registry(db)
        await db.commit()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    try:
        await authenticate_admin(client, platform_super=False, roles=("admin",))
        readable = await client.get("/admin/api/access/workspace")
        assert readable.status_code == 200, readable.text
        payload = readable.json()
        # 非超管绑不了平台级权限：页面 / 组件上对应的叶子必须是不可绑。
        dashboard = _page(payload, "dashboard")
        assert all(leaf["bindable"] for leaf in dashboard["permissions"])
        assert "platform_admin.owner" not in {
            leaf["id"] for leaf in payload["otherPermissions"]
        }

        unknown = await client.put(
            "/admin/api/access/bindings",
            json={"pages": {"agents": ["cross_tenant.read"]}},
        )
        assert unknown.status_code == 400, unknown.text
        assert unknown.json()["code"] == "invalid_input"

        forbidden = await client.put(
            "/admin/api/access/bindings",
            json={"pages": {"agents": ["platform_admin.owner"]}},
        )
        assert forbidden.status_code == 403, forbidden.text
        assert forbidden.json()["code"] == "forbidden"
    finally:
        await client.aclose()


async def test_workspace_requires_login() -> None:
    """没登录一律 401。"""
    from services.admin_web.app import app as admin_asgi_app

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app), base_url="http://test"
    )
    try:
        response = await client.get("/admin/api/access/workspace")
        assert response.status_code == 401, response.text
    finally:
        await client.aclose()


@pytest.fixture
async def admin_client():
    """带平台超级管理员会话的 ASGI 客户端，用完关闭。"""
    client = await _client()
    try:
        yield client
    finally:
        await client.aclose()


async def test_workspace_payload_has_no_tenant(admin_client) -> None:
    """工作区载荷不再有租户选项，绑定里不再有 tenantId。"""
    resp = await admin_client.get("/admin/api/access/workspace")
    assert resp.status_code == 200
    body = resp.json()
    assert "tenantOptions" not in body
    for bindings in body["bindings"]["pages"].values():
        for binding in bindings:
            assert "tenantId" not in binding
    for bindings in body["bindings"]["components"].values():
        for binding in bindings:
            assert "tenantId" not in binding


async def test_tenant_query_param_is_ignored(admin_client) -> None:
    """管理的查询参数不再接受 tenantId，带了也照常返回 200。"""
    resp = await admin_client.get("/admin/api/agents", params={"tenantId": "acme"})
    assert resp.status_code == 200