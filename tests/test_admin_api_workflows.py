"""管理面 JSON API —— 工作流资源（V4.10）。

锁住两件事：**不带 definition 的更新只改元信息、不碰图定义**（画布
保存时才带 definition 走整图校验），以及新建时初始 Agent 必须真实存在
且已启用。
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


from app.repo.agent_repo import agent_repo
from app.repo.workflow_repo import workflow_repo


async def test_workflow_crud_round_trip() -> None:
    """创建 → 读取 → 启停 → 删除。"""
    client = await _client()
    code = f"wf-{uuid.uuid4().hex[:8]}"
    agent_code = f"agent-{uuid.uuid4().hex[:8]}"
    try:
        async with AdminSessionLocal() as db:
            await agent_repo.create(
                db,
                code=agent_code,
                tenant_id=None,
                name="入口 Agent",
                description="",
                system_prompt="hi",
                model="m",
                llm_endpoint_code="",
                base_url="",
                api_key_cipher="",
                tools=[],
                skills=[],
                enabled=1,
            )
            await db.commit()

        created = await client.post(
            "/admin/api/workflows",
            headers=_headers(client),
            json={
                "code": code,
                "name": "演示工作流",
                "description": "用于测试",
                "agentCode": agent_code,
                "enabled": True,
            },
        )
        assert created.status_code == 201, created.text
        item = created.json()["item"]
        assert item["code"] == code
        # 新建只生成单节点骨架，图交给画布。
        assert item["nodeCount"] == 1

        fetched = await client.get(f"/admin/api/workflows/{code}")
        assert fetched.status_code == 200
        definition = fetched.json()["item"]["definition"]
        assert definition["nodes"][0]["agentCode"] == agent_code

        toggled = await client.post(
            f"/admin/api/workflows/{code}/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert toggled.status_code == 200
        assert toggled.json()["item"]["enabled"] is False

        removed = await client.delete(
            f"/admin/api/workflows/{code}", headers=_headers(client)
        )
        assert removed.status_code == 200
        assert removed.json()["ok"] is True
    finally:
        async with AdminSessionLocal() as db:
            await workflow_repo.delete(db, code)
            await agent_repo.delete(db, agent_code)
            await db.commit()
        await client.aclose()


async def test_workflow_metadata_update_does_not_touch_definition() -> None:
    """只改名称（不带 definition）不能动图定义。"""
    client = await _client()
    code = f"wf-{uuid.uuid4().hex[:8]}"
    agent_code = f"agent-{uuid.uuid4().hex[:8]}"
    try:
        async with AdminSessionLocal() as db:
            await agent_repo.create(
                db,
                code=agent_code,
                tenant_id=None,
                name="入口 Agent",
                description="",
                system_prompt="hi",
                model="m",
                llm_endpoint_code="",
                base_url="",
                api_key_cipher="",
                tools=[],
                skills=[],
                enabled=1,
            )
            await db.commit()
        await client.post(
            "/admin/api/workflows",
            headers=_headers(client),
            json={
                "code": code,
                "name": "原名",
                "agentCode": agent_code,
                "enabled": True,
            },
        )
        before = (await client.get(f"/admin/api/workflows/{code}")).json()["item"]

        updated = await client.put(
            f"/admin/api/workflows/{code}",
            headers=_headers(client),
            json={"name": "新名"},
        )
        assert updated.status_code == 200, updated.text
        after = (await client.get(f"/admin/api/workflows/{code}")).json()["item"]
        assert after["name"] == "新名"
        # 不带 definition 的更新不碰图定义（带 definition 的整图保存见
        # tests/test_admin_workflow_canvas.py）。
        assert after["definition"] == before["definition"]
    finally:
        async with AdminSessionLocal() as db:
            await workflow_repo.delete(db, code)
            await agent_repo.delete(db, agent_code)
            await db.commit()
        await client.aclose()


async def test_workflow_create_requires_existing_agent() -> None:
    """初始 Agent 必须真实存在。"""
    client = await _client()
    try:
        response = await client.post(
            "/admin/api/workflows",
            headers=_headers(client),
            json={
                "code": f"wf-{uuid.uuid4().hex[:8]}",
                "name": "坏工作流",
                "agentCode": "does-not-exist",
                "enabled": True,
            },
        )
    finally:
        await client.aclose()

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "invalid_input"
    assert "agentCode" in body["fieldErrors"]


async def test_workflow_write_requires_csrf_header() -> None:
    """写操作缺 CSRF 头一律 403。"""
    client = await _client()
    try:
        response = await client.post(
            "/admin/api/workflows",
            json={
                "code": f"wf-{uuid.uuid4().hex[:8]}",
                "name": "无令牌",
                "agentCode": "x",
            },
        )
    finally:
        await client.aclose()

    assert response.status_code == 403
    assert response.json()["code"] == "invalid_csrf"


async def test_workflow_list_requires_authentication() -> None:
    """未登录返回 401 JSON。"""
    from services.admin_web.app import app as admin_asgi_app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    ) as client:
        response = await client.get("/admin/api/workflows")

    assert response.status_code == 401
    assert response.json()["code"] == "unauthorized"


async def test_workflow_bound_as_orchestration_is_protected() -> None:
    """被智能体绑成编排的工作流不能删、不能停用（V4.14）。

    否则那个智能体的入口会立刻 409——与其等用户撞上，不如在管理面拦下。
    """
    client = await _client()
    code = f"wf-{uuid.uuid4().hex[:8]}"
    agent_code = f"agent-{uuid.uuid4().hex[:8]}"
    try:
        async with AdminSessionLocal() as db:
            await workflow_repo.create(
                db,
                code=code,
                name="编排",
                description="",
                definition={"nodes": [{"id": "n1", "agentCode": "placeholder"}]},
                enabled=1,
            )
            await agent_repo.create(
                db,
                code=agent_code,
                tenant_id=None,
                name="入口智能体",
                description="",
                system_prompt="hi",
                model="m",
                llm_endpoint_code="",
                base_url="",
                api_key_cipher="",
                tools=[],
                skills=[],
                workflow_code=code,
                enabled=1,
            )
            await db.commit()

        blocked_delete = await client.delete(
            f"/admin/api/workflows/{code}", headers=_headers(client)
        )
        assert blocked_delete.status_code == 409, blocked_delete.text
        assert blocked_delete.json()["code"] == "workflow_in_use"

        blocked_toggle = await client.post(
            f"/admin/api/workflows/{code}/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert blocked_toggle.status_code == 409, blocked_toggle.text
        assert blocked_toggle.json()["code"] == "workflow_in_use"

        blocked_put = await client.put(
            f"/admin/api/workflows/{code}",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert blocked_put.status_code == 409, blocked_put.text

        # 启用方向不拦：绑着编排不等于不能把它打开。
        allowed = await client.post(
            f"/admin/api/workflows/{code}/toggle",
            headers=_headers(client),
            json={"enabled": True},
        )
        assert allowed.status_code == 200, allowed.text
    finally:
        await client.aclose()


async def test_workflow_templates_build_common_agent_flows() -> None:
    """V4.16：选模板即可生成常用多节点骨架，非法模板字段级 400。"""
    client = await _client()
    agent_code = f"tmpl-agent-{uuid.uuid4().hex[:8]}"
    code = f"tmpl-wf-{uuid.uuid4().hex[:8]}"
    bad_code = f"tmpl-bad-{uuid.uuid4().hex[:8]}"
    try:
        async with AdminSessionLocal() as db:
            await agent_repo.create(
                db,
                code=agent_code,
                tenant_id=None,
                name="模板 Agent",
                description="",
                system_prompt="hi",
                model="m",
                llm_endpoint_code="",
                base_url="",
                api_key_cipher="",
                tools=[],
                skills=[],
                enabled=1,
            )
            await db.commit()

        listed = await client.get("/admin/api/workflows")
        assert listed.status_code == 200
        templates = listed.json()["options"]["templates"]
        assert any(item["id"] == "parallel_review" for item in templates)

        created = await client.post(
            "/admin/api/workflows",
            headers=_headers(client),
            json={
                "code": code,
                "name": "并行评审",
                "agentCode": agent_code,
                "templateId": "parallel_review",
                "enabled": True,
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["item"]["nodeCount"] == 4

        fetched = await client.get(f"/admin/api/workflows/{code}")
        definition = fetched.json()["item"]["definition"]
        assert definition["entry"] == "draft"
        assert any(
            node.get("agentOverrides") for node in definition["nodes"]
        )

        bad = await client.post(
            "/admin/api/workflows",
            headers=_headers(client),
            json={
                "code": bad_code,
                "name": "坏模板",
                "agentCode": agent_code,
                "templateId": "no-such-template",
                "enabled": True,
            },
        )
        assert bad.status_code == 400, bad.text
        assert "templateId" in bad.json()["fieldErrors"]
    finally:
        async with AdminSessionLocal() as db:
            await workflow_repo.delete(db, code)
            await agent_repo.delete(db, agent_code)
            await db.commit()
        await client.aclose()
