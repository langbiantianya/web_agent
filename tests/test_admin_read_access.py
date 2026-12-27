"""管理面**读**端点的角色级权限（S1）。

读路径过去只做「已登录 + Origin」两步判定：``page_code`` / ``component_code``
传进 ``authorize`` 却从不使用，于是租户内的角色级读权限完全失效——只含
``agent.read`` 的角色照样能读到本租户全部 Agent 配置。

这里钉死两件事：

1. **读端点按页面可见性判定**：没有该页面权限的读请求一律 404（与写路径
   同一套错误语义，不泄露资源是否存在）；
2. **两套管理面 API 同一口径**：遗留的 FastAPI 层（``/api/*``）与 JSON API 层
   （``/admin/api/*``）对同一个角色给出同一个答案。
"""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import authenticate_admin


async def _oauth_client(roles: tuple[str, ...]) -> httpx.AsyncClient:
    """建立带 OAuth 管理员会话的管理面客户端（**不是**平台超管）。"""
    from services.admin_web.app import app as admin_asgi_app

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    await authenticate_admin(
        client, platform_super=False, roles=roles, tenant_id="default"
    )
    return client


@pytest.mark.asyncio
async def test_read_endpoints_honour_page_permissions():
    """只读角色能读自己有权看的页面，读不到无权页面。"""
    client = await _oauth_client(("viewer",))
    try:
        # viewer 有 agent.read / audit.read：这两个页面读得到。
        agents = await client.get("/admin/api/agents")
        assert agents.status_code == 200, agents.text
        audit = await client.get("/admin/api/audit")
        assert audit.status_code == 200, audit.text

        # 「访问控制」页要 admin_ui.manage、「平台超管」页要 platform_admin.owner、
        # 「OAuth 供应商」页要 oauth_provider.read —— viewer 一条都没有。
        for path in (
            "/admin/api/access/pages",
            "/admin/api/platform-admins",
            "/admin/api/oauth-providers",
        ):
            denied = await client.get(path)
            assert denied.status_code == 404, (path, denied.status_code, denied.text)
            assert denied.json()["code"] == "not_found", denied.text
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_read_endpoints_reject_anonymous_callers():
    """没登录仍然 401：读端点的权限判定不能把认证也放过去。"""
    from services.admin_web.app import app as admin_asgi_app

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app), base_url="http://test"
    )
    try:
        response = await client.get("/admin/api/agents")
        assert response.status_code == 401, response.text
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_legacy_and_json_layers_agree_on_the_same_role():
    """两套管理面 API 对同一角色给出同一个答案。"""
    from services.admin_web.app import app as admin_asgi_app

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    await authenticate_admin(
        client, platform_super=False, roles=("viewer",), tenant_id="default"
    )
    try:
        # 遗留 FastAPI 层：读放行、写拒绝。
        legacy_read = await client.get("/api/agents")
        assert legacy_read.status_code == 200, legacy_read.text
        legacy_write = await client.post(
            "/api/agents",
            json={
                "code": "denied-agent",
                "name": "Denied",
                "system_prompt": "denied",
                "model": "fake-model",
            },
        )
        assert legacy_write.status_code == 403, legacy_write.text

        # 新 JSON 层：读同样放行（viewer 有 agent.read）。
        json_read = await client.get("/admin/api/agents")
        assert json_read.status_code == 200, json_read.text
    finally:
        await client.aclose()
