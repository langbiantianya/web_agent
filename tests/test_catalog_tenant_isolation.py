"""目录与会话入口的租户隔离（I10）。

``/api/catalog`` 与 ``POST /api/conversations`` 都是登录用户可调用的客户端接口，
而 Agent 表带 ``tenant_id``：两处都不带租户条件时，租户 A 能看到租户 B 全部
Agent 的 code / 名称 / 模型，还能直接拿 B 的 ``agent_code`` 建会话把请求跑在
B 的配置上。

对照：``/api/selfcheck`` 读同一张表时传了 ``tenant_id``——隔离是设计意图，
目录接口只是漏网。这里把两条路径都钉住，并顺带验证**本租户**的 Agent 仍然
可见、可绑定（修复不能退化成「谁都看不到」）。
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.config.db import SessionLocal
from app.core.crypto import encrypt
from app.repo.agent_repo import agent_repo
from app.repo.workflow_repo import workflow_repo
from tests.conftest import admin_api_app, authenticate_client


def _code(prefix: str) -> str:
    """带随机后缀的 code，避免与其它模块留下的数据撞唯一约束。"""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.fixture
async def seeded():
    """建一条工作流 + 两个租户各自的 Agent。

    Returns:
        ``(workflow_code, agent_a_code, agent_b_code)``。
    """
    wf_code = _code("wf-iso")
    agent_a = _code("agent-a")
    agent_b = _code("agent-b")
    async with SessionLocal() as db:
        await workflow_repo.create(
            db,
            code=wf_code,
            name="隔离测试工作流",
            enabled=1,
            definition={
                "entry": "n1",
                "nodes": [{"id": "n1", "agentCode": agent_a, "outputKey": "o"}],
                "edges": [],
            },
        )
        for code, tenant in ((agent_a, "tenant-a"), (agent_b, "tenant-b")):
            await agent_repo.create(
                db,
                code=code,
                tenant_id=tenant,
                name=code,
                system_prompt="x",
                model="fake-model",
                base_url="http://127.0.0.1:1/v1",
                api_key_cipher=encrypt("k"),
                workflow_code=wf_code,
                enabled=1,
            )
    return wf_code, agent_a, agent_b


@pytest.fixture
async def app():
    """走完整 lifespan 的应用（会话/目录接口不依赖后台 worker）。"""
    application = admin_api_app()
    async with application.router.lifespan_context(application):
        yield application


async def _client_for(app, tenant_id: str, username: str) -> httpx.AsyncClient:
    """给某个租户的登录用户造一个带真实会话的客户端。"""
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        timeout=30,
    )
    await authenticate_client(client, username=username, tenant_id=tenant_id)
    return client


async def test_catalog_only_lists_agents_of_own_tenant(app, seeded):
    """目录里只出现本租户的 Agent。"""
    _, agent_a, agent_b = seeded
    client = await _client_for(app, "tenant-a", "catalog-user-a")
    try:
        resp = await client.get("/api/catalog")
        assert resp.status_code == 200, resp.text
        codes = {item["code"] for item in resp.json()["agents"]}
        assert agent_a in codes
        assert agent_b not in codes
    finally:
        await client.aclose()


async def test_conversation_cannot_bind_other_tenant_agent(app, seeded):
    """拿别的租户的 agent_code 建会话 → 404，且不会创建会话。"""
    _, _agent_a, agent_b = seeded
    client = await _client_for(app, "tenant-a", "catalog-user-a2")
    try:
        resp = await client.post(
            "/api/conversations", json={"agent_code": agent_b}
        )
        assert resp.status_code == 404, resp.text
    finally:
        await client.aclose()


async def test_conversation_can_bind_own_tenant_agent(app, seeded):
    """修复不能把本租户的入口也关掉。"""
    _, agent_a, _agent_b = seeded
    client = await _client_for(app, "tenant-a", "catalog-user-a3")
    try:
        resp = await client.post(
            "/api/conversations", json={"agent_code": agent_a}
        )
        assert resp.status_code == 201, resp.text
    finally:
        await client.aclose()


async def test_catalog_supports_pagination_and_reports_truncation(app, seeded):
    """审查 M8：目录支持 limit/offset，响应带总数与 has_more，截断不再静默。"""
    _, agent_a, _agent_b = seeded
    client = await _client_for(app, "tenant-a", "catalog-user-page")
    try:
        full = await client.get("/api/catalog")
        assert full.status_code == 200, full.text
        body = full.json()
        total = body["pagination"]["total_agents"]
        assert total >= 1
        assert body["pagination"]["limit"] == 500
        assert body["pagination"]["offset"] == 0
        assert body["pagination"]["has_more_agents"] is False
        assert body["pagination"]["total_workflows"] >= 1

        page1 = await client.get("/api/catalog", params={"limit": 1, "offset": 0})
        assert page1.status_code == 200, page1.text
        p1 = page1.json()
        assert len(p1["agents"]) == 1
        assert p1["pagination"]["limit"] == 1
        assert p1["pagination"]["total_agents"] == total
        assert p1["pagination"]["has_more_agents"] is (total > 1)
        assert p1["agents"][0]["code"] == body["agents"][0]["code"]

        page2 = await client.get("/api/catalog", params={"limit": 1, "offset": 1})
        assert page2.status_code == 200, page2.text
        p2 = page2.json()
        if total > 1:
            assert p2["agents"][0]["code"] != p1["agents"][0]["code"]

        # 超过单页上限与非法 offset 都被参数校验拒绝，而不是静默截断。
        assert (
            await client.get("/api/catalog", params={"limit": 501})
        ).status_code == 400
        assert (
            await client.get("/api/catalog", params={"offset": -1})
        ).status_code == 400
    finally:
        await client.aclose()
