"""管理面 JSON API —— 访问控制矩阵（V4.10）。

锁住四件事：**关键页面不能被清空**、**租户级绑定不能是空集**、
**写操作缺 CSRF 头要被拒**、以及**越权绑定别人租户要被拒**。
"""

from __future__ import annotations

import uuid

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
            username=f"api_{tag}",
            email=f"api-{tag}@example.com",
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


async def test_access_pages_list_and_save() -> None:
    """页面权限矩阵可读、可保存，保存后能读回来。"""
    client = await _client()
    try:
        listed = await client.get("/admin/api/access/pages")
        assert listed.status_code == 200, listed.text
        payload = listed.json()
        codes = {item["code"] for item in payload["items"]}
        assert "agents" in codes
        assert payload["permissionOptions"]

        saved = await client.put(
            "/admin/api/access/pages/agents",
            headers=_headers(client),
            json={"tenantId": None, "permissions": ["agent.read"]},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["item"]["permissions"] == ["agent.read"]

        again = await client.get("/admin/api/access/pages")
        item = next(
            row for row in again.json()["items"] if row["code"] == "agents"
        )
        global_binding = next(
            binding for binding in item["bindings"] if binding["tenantId"] is None
        )
        assert global_binding["permissions"] == ["agent.read"]
    finally:
        await client.aclose()


async def test_access_pages_rejects_empty_and_missing_csrf() -> None:
    """关键页面不能清空；缺 CSRF 头一律 403。"""
    client = await _client()
    try:
        critical = await client.put(
            "/admin/api/access/pages/dashboard",
            headers=_headers(client),
            json={"tenantId": None, "permissions": []},
        )
        assert critical.status_code == 400, critical.text
        assert critical.json()["code"] == "invalid_input"

        without_csrf = await client.put(
            "/admin/api/access/pages/agents",
            json={"tenantId": None, "permissions": ["agent.read"]},
        )
        assert without_csrf.status_code == 403, without_csrf.text
        assert without_csrf.json()["code"] == "invalid_csrf"

        unknown = await client.put(
            "/admin/api/access/pages/agents",
            headers=_headers(client),
            json={"tenantId": None, "permissions": ["not_a_permission.read"]},
        )
        assert unknown.status_code == 400, unknown.text
        assert unknown.json()["code"] == "invalid_input"
    finally:
        await client.aclose()


async def test_access_components_list_and_save() -> None:
    """组件权限矩阵可读、可保存。"""
    client = await _client()
    try:
        listed = await client.get("/admin/api/access/components")
        assert listed.status_code == 200, listed.text
        items = listed.json()["items"]
        assert any(
            item["pageCode"] == "agents" and item["componentCode"] == "agent_editor"
            for item in items
        )

        saved = await client.put(
            "/admin/api/access/components/agents/agent_editor",
            headers=_headers(client),
            json={"tenantId": None, "permissions": ["agent.write"]},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["item"]["permissions"] == ["agent.write"]

        missing = await client.put(
            "/admin/api/access/components/agents/not_a_component",
            headers=_headers(client),
            json={"tenantId": None, "permissions": ["agent.write"]},
        )
        assert missing.status_code == 404, missing.text
    finally:
        await client.aclose()


async def test_access_pages_rejects_invalid_tenant_scope() -> None:
    """租户标识不合法时是 400（写错了），不是 403（被拒绝）。"""
    client = await _client()
    try:
        response = await client.put(
            "/admin/api/access/pages/agents",
            headers=_headers(client),
            json={"tenantId": "not a tenant!", "permissions": ["agent.read"]},
        )
        assert response.status_code == 400, response.text
        assert response.json()["code"] == "invalid_input"
    finally:
        await client.aclose()


# ---------------------------------------------------------------------------
# 权限树（V4.14）
#
# 页面权限配置从「逐页打勾的矩阵」换成大部分 admin 后台用的权限树：
# 导航分组 → 页面 → 权限。这里锁住树本身的形状、整树保存的语义、
# 以及「先全量校验、后写库」这条原子性——任何一页不合法，整批都不落地。
# ---------------------------------------------------------------------------


def _global_permissions(payload: dict, code: str) -> list[str] | None:
    """从列表响应里取某页面的全局绑定（没有绑定时返回 None）。"""
    item = next(row for row in payload["items"] if row["code"] == code)
    binding = next(
        (entry for entry in item["bindings"] if entry["tenantId"] is None), None
    )
    return None if binding is None else binding["permissions"]


def _tenant_permissions(payload: dict, code: str, tenant_id: str) -> list[str] | None:
    """从列表响应里取某页面某租户的覆盖（没有覆盖时返回 None）。"""
    item = next(row for row in payload["items"] if row["code"] == code)
    binding = next(
        (entry for entry in item["bindings"] if entry["tenantId"] == tenant_id), None
    )
    return None if binding is None else binding["permissions"]


async def test_access_pages_tree_shape_and_roundtrip() -> None:
    """权限树是「导航分组 → 页面 → 权限」三层，整树保存后能逐页读回来。"""
    client = await _client()
    try:
        listed = await client.get("/admin/api/access/pages")
        assert listed.status_code == 200, listed.text
        payload = listed.json()

        tree = payload["tree"]
        assert tree, "权限树不能为空"
        keys = [group["key"] for group in tree]
        assert "Access control" in keys
        assert len(keys) == len(set(keys)), "分组 key 不能重复"

        bindable_ids = {item["id"] for item in payload["permissionOptions"]}
        group = next(entry for entry in tree if entry["key"] == "Access control")
        page = next(entry for entry in group["pages"] if entry["code"] == "access_pages")
        assert page["title"] == "Page permissions"
        assert page["critical"] is True
        leaf = next(entry for entry in page["permissions"] if entry["id"] == "admin_ui.manage")
        assert leaf["object"] == "admin_ui"
        assert leaf["action"] == "manage"
        assert leaf["description"]

        # 每个叶子的 bindable 必须与保存时的判定同源（permissionOptions）；
        # 树里不能出现列表之外的权限 id。
        for entry in tree:
            for tree_page in entry["pages"]:
                for tree_leaf in tree_page["permissions"]:
                    assert tree_leaf["bindable"] is (tree_leaf["id"] in bindable_ids)

        saved = await client.put(
            "/admin/api/access/pages",
            headers=_headers(client),
            json={
                "tenantId": None,
                "pages": {"skills": ["skill.read"], "llm": ["llm.read"]},
            },
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()["saved"]
        assert {row["pageCode"] for row in body} == {"skills", "llm"}
        assert all(row["tenantId"] is None for row in body)

        again = await client.get("/admin/api/access/pages")
        reloaded = again.json()
        assert _global_permissions(reloaded, "skills") == ["skill.read"]
        assert _global_permissions(reloaded, "llm") == ["llm.read"]
    finally:
        await client.aclose()


async def test_access_pages_tree_validates_everything_before_writing() -> None:
    """关键页面不能清空、未知页面 404、缺 CSRF 403；失败的批次整批不落地。"""
    client = await _client()
    try:
        before = (await client.get("/admin/api/access/pages")).json()

        critical = await client.put(
            "/admin/api/access/pages",
            headers=_headers(client),
            json={"tenantId": None, "pages": {"dashboard": []}},
        )
        assert critical.status_code == 400, critical.text
        assert critical.json()["code"] == "invalid_input"

        # 同一批里既有合法页面又有未知页面：整批 404，合法那页也不能被改掉。
        mixed = await client.put(
            "/admin/api/access/pages",
            headers=_headers(client),
            json={"tenantId": None, "pages": {"mcp": ["mcp.read"], "no_such_page": []}},
        )
        assert mixed.status_code == 404, mixed.text
        assert mixed.json()["code"] == "not_found"
        after = (await client.get("/admin/api/access/pages")).json()
        assert _global_permissions(after, "mcp") == _global_permissions(before, "mcp")

        without_csrf = await client.put(
            "/admin/api/access/pages",
            json={"tenantId": None, "pages": {"skills": ["skill.read"]}},
        )
        assert without_csrf.status_code == 403, without_csrf.text
        assert without_csrf.json()["code"] == "invalid_csrf"

        empty_pages = await client.put(
            "/admin/api/access/pages",
            headers=_headers(client),
            json={"tenantId": None, "pages": {}},
        )
        assert empty_pages.status_code == 400, empty_pages.text

        bad_shape = await client.put(
            "/admin/api/access/pages",
            headers=_headers(client),
            json={"tenantId": None, "pages": {"skills": "skill.read"}},
        )
        assert bad_shape.status_code == 400, bad_shape.text

        unknown_permission = await client.put(
            "/admin/api/access/pages",
            headers=_headers(client),
            json={"tenantId": None, "pages": {"skills": ["nope.read"]}},
        )
        assert unknown_permission.status_code == 400, unknown_permission.text
    finally:
        await client.aclose()


async def test_access_pages_tree_tenant_override_and_fallback() -> None:
    """租户范围非空 = 写覆盖；空数组 = 删掉覆盖、回落全局，全局绑定不受影响。"""
    client = await _client()
    try:
        global_save = await client.put(
            "/admin/api/access/pages",
            headers=_headers(client),
            json={"tenantId": None, "pages": {"audit": ["audit.read"]}},
        )
        assert global_save.status_code == 200, global_save.text

        override = await client.put(
            "/admin/api/access/pages",
            headers=_headers(client),
            json={"tenantId": "default", "pages": {"audit": ["audit.read"]}},
        )
        assert override.status_code == 200, override.text
        assert override.json()["saved"][0]["tenantId"] == "default"

        listed = (await client.get("/admin/api/access/pages")).json()
        assert _tenant_permissions(listed, "audit", "default") == ["audit.read"]
        assert _global_permissions(listed, "audit") == ["audit.read"]

        fallback = await client.put(
            "/admin/api/access/pages",
            headers=_headers(client),
            json={"tenantId": "default", "pages": {"audit": []}},
        )
        assert fallback.status_code == 200, fallback.text
        assert fallback.json()["saved"][0]["permissions"] == []

        listed = (await client.get("/admin/api/access/pages")).json()
        assert _tenant_permissions(listed, "audit", "default") is None
        assert _global_permissions(listed, "audit") == ["audit.read"]
    finally:
        await client.aclose()


async def test_access_pages_tree_blocks_out_of_scope_permissions() -> None:
    """租户管理员在树上勾了超出自身范围的权限：整批 403，不落地。"""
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
        await authenticate_admin(client, platform_super=False, roles=("tenant_admin",))
        response = await client.put(
            "/admin/api/access/pages",
            json={"tenantId": None, "pages": {"agents": ["cross_tenant.read"]}},
        )
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "forbidden"
    finally:
        await client.aclose()
