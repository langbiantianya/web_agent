"""单租户语义：目录列出全部启用 Agent；不存在的 agent_code 仍 404。"""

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
    """建一条工作流 + 两个启用的 Agent。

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
        for code in (agent_a, agent_b):
            await agent_repo.create(
                db,
                code=code,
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


async def _client_for(app, username: str) -> httpx.AsyncClient:
    """给登录用户造一个带真实会话的客户端。"""
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        timeout=30,
    )
    await authenticate_client(client, username=username)
    return client


async def test_catalog_lists_all_enabled_agents(app, seeded) -> None:
    """单租户语义：目录列出全部启用的 Agent。"""
    _, agent_a, agent_b = seeded
    client = await _client_for(app, "catalog-user-a")
    try:
        resp = await client.get("/api/catalog")
        assert resp.status_code == 200, resp.text
        codes = {item["code"] for item in resp.json()["agents"]}
        assert {agent_a, agent_b} <= codes
    finally:
        await client.aclose()


async def test_conversation_rejects_unknown_agent(app, seeded) -> None:
    """不存在的 agent_code 仍返回 404。"""
    client = await _client_for(app, "catalog-user-a2")
    try:
        resp = await client.post(
            "/api/conversations", json={"agent_code": "does-not-exist"}
        )
        assert resp.status_code == 404, resp.text
    finally:
        await client.aclose()


async def test_conversation_accepts_known_agent(app, seeded) -> None:
    """已知 agent_code 创建会话返回 201。"""
    _, agent_a, _ = seeded
    client = await _client_for(app, "catalog-user-known")
    try:
        resp = await client.post(
            "/api/conversations", json={"agent_code": agent_a}
        )
        assert resp.status_code == 201, resp.text
    finally:
        await client.aclose()


async def test_catalog_supports_pagination_and_reports_truncation(app, seeded) -> None:
    """审查 M8：目录支持 limit/offset，响应带总数与 has_more，截断不再静默。"""
    _, agent_a, _agent_b = seeded
    client = await _client_for(app, "catalog-user-page")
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
