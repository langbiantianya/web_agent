"""画布已迁进 SvelteKit：Python 侧不再提供片段页、静态脚本或样式。

V4.10 阶段 D 曾把画布做成 Python 渲染的 island 片段
（``/admin/workflows/{code}/canvas``），再由 SvelteKit 外壳用 iframe 承载。
画布整体迁进 SvelteKit、且 admin-ui 改为 SSG 之后：

1. 旧片段页、旧表单端点（``/admin/workflows/{code}/update``、
   ``/admin/workflows/validate``）与 ``/admin/static/*`` 都必须 404；
2. Python 只剩 JSON API 与静态站点分发：详情（含图定义 + 可用 Agent）、
   校验、保存是 API；页面地址回的是 ``build/`` 里的静态 HTML 壳；
3. 所有响应（含 JSON API 与静态壳）统一 ``X-Frame-Options: DENY`` /
   ``frame-ancestors 'none'``。
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.config.settings import settings
from app.repo.agent_repo import agent_repo
from app.repo.workflow_repo import workflow_repo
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
            username=f"canvas_{tag}",
            email=f"canvas-{tag}@example.com",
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


async def _seed_workflow(client: httpx.AsyncClient) -> tuple[str, str]:
    """建一个 Agent 与一个工作流，返回它们的 code。"""
    code = f"wf-{uuid.uuid4().hex[:8]}"
    agent_code = f"agent-{uuid.uuid4().hex[:8]}"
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
        headers={"x-csrf-token": client.cookies.get(super_csrf_cookie_name()) or ""},
        json={
            "code": code,
            "name": "画布演示",
            "description": "",
            "agentCode": agent_code,
            "enabled": True,
        },
    )
    assert created.status_code == 201, created.text
    return code, agent_code


@pytest.mark.asyncio
async def test_legacy_canvas_endpoints_and_assets_are_gone(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """旧画布端点与 Python 静态资源必须消失；页面地址只回 SSG 静态壳。

    ``admin_ui_dist_dir`` 指向一份临时构建产物：页面地址回的必须是这份文件
    的原文（SvelteKit 的静态 HTML 壳），而不是 Python 渲染的画布片段。
    """
    dist = tmp_path / "dist"
    dist.mkdir()
    fallback = '<!doctype html><div id="spa-fallback"></div>'
    login = '<!doctype html><div id="login-shell"></div>'
    (dist / "200.html").write_text(fallback, encoding="utf-8")
    (dist / "login.html").write_text(login, encoding="utf-8")
    monkeypatch.setattr(settings, "admin_ui_dist_dir", str(dist))

    client = await _client()
    code, agent_code = await _seed_workflow(client)
    csrf = client.cookies.get(super_csrf_cookie_name()) or ""
    try:
        # 旧的 /admin/static/* 静态资源已经删掉：带扩展名的路径找不到就是
        # 404，**不能**回退成 HTML 壳。
        for path in (
            "/admin/static/workflow-editor.js",
            "/admin/static/workflow-editor-core.js",
            "/admin/static/workflow-editor.css",
            "/admin/static/admin.css",
            "/admin/static/admin-ui.js",
        ):
            response = await client.get(path)
            assert response.status_code == 404, f"{path} 仍是 Python 静态资源：{response.status_code}"

        # 旧画布片段路由没有 Python 端点：命中的只是 SPA 回退壳，不含片段。
        fragment = await client.get(f"/admin/workflows/{code}/canvas")
        assert fragment.status_code == 200
        assert fragment.text == fallback
        assert fragment.headers["content-type"].startswith("text/html")

        # 页面地址由静态壳服务（构建产物原文），不是 Python 渲染的页面。
        login_page = await client.get("/admin/login")
        assert login_page.status_code == 200
        assert login_page.text == login
        workflow_page = await client.get(f"/admin/workflows/{code}")
        assert workflow_page.status_code == 200
        assert workflow_page.text == fallback

        # 旧的画布表单写路径也不该活着。
        old_update = await client.post(
            f"/admin/workflows/{code}/update",
            data={"csrf_token": csrf, "definition": "{}"},
        )
        assert old_update.status_code == 404, old_update.text
        old_validate = await client.post(
            "/admin/workflows/validate",
            json={"csrf_token": csrf, "definition": {"nodes": [], "edges": []}},
        )
        assert old_validate.status_code == 404, old_validate.text
    finally:
        async with AdminSessionLocal() as db:
            await workflow_repo.delete(db, code)
            await agent_repo.delete(db, agent_code)
            await db.commit()
        await client.aclose()


@pytest.mark.asyncio
async def test_workflow_detail_api_feeds_the_sveltekit_canvas() -> None:
    """画布需要的三样东西都在详情 JSON 里：图定义、可用 Agent、写权限。"""
    client = await _client()
    code, agent_code = await _seed_workflow(client)
    try:
        response = await client.get(f"/admin/api/workflows/{code}")
        assert response.status_code == 200, response.text
        payload = response.json()
        item = payload["item"]
        assert item["definition"]["nodes"][0]["agentCode"] == agent_code
        assert isinstance(payload["agents"], list)
        assert any(agent["code"] == agent_code for agent in payload["agents"])
        assert payload["canWrite"] is True
    finally:
        async with AdminSessionLocal() as db:
            await workflow_repo.delete(db, code)
            await agent_repo.delete(db, agent_code)
            await db.commit()
        await client.aclose()


@pytest.mark.asyncio
async def test_python_responses_deny_framing() -> None:
    """Python 侧不再有可嵌入页面：所有响应都禁止被 iframe 承载。"""
    client = await _client()
    try:
        response = await client.get("/admin/api/session")
        assert response.status_code == 200, response.text
        assert response.headers.get("x-frame-options") == "DENY"
        assert "frame-ancestors 'none'" in response.headers.get(
            "content-security-policy", ""
        )
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_canvas_api_requires_login() -> None:
    """未登录拿不到画布需要的 JSON。"""
    from services.admin_web.app import app as admin_asgi_app

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    try:
        response = await client.get("/admin/api/workflows/whatever")
        assert response.status_code == 401
    finally:
        await client.aclose()
