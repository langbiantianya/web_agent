"""资源 code 的自动生成（V4.18）。

新建 Agent / 工作流 / LLM 端点 / 技能 / MCP 服务器时不再强制管理员手填
``code``：不传就按名字（或初始 Agent）生成一个合法且唯一的 slug，显式传了
就仍按原规则校验。这里钉住：slug 规则、撞名后缀、纯中文名的随机兜底，以及
五类资源「不传 code 也能建出来」。
"""

from __future__ import annotations

import re
import uuid

import httpx
import pytest

from services.admin_web.accounts import create_super_admin_session
from services.admin_web.codegen import generate_code, slugify
from services.admin_web.db import AdminSessionLocal
from services.admin_web.notifications import DeliveryResult
from services.admin_web.registry import seed_registry
from services.admin_web.security import super_csrf_cookie_name, super_session_cookie_name

#: 技能 / MCP 的 code 规则（见 app/schemas/skill.py 的 CODE_PATTERN）。
SLUG_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
#: Agent / 工作流 / LLM 端点的 code 规则。
WIDE_PATTERN = re.compile(r"^[A-Za-z0-9_\-]+$")


def test_slugify_lowercases_and_collapses_punctuation() -> None:
    """名字里的空白 / 符号压成连字符，转小写，去首尾连字符，限长。"""
    assert slugify("My Agent v2!") == "my-agent-v2"
    assert slugify("  --Hello__World-- ") == "hello-world"
    assert slugify("智能助手") == ""
    assert len(slugify("a" * 200)) <= 48


async def test_generate_code_avoids_collisions() -> None:
    """撞名时依次加 -2 / -3；纯中文名退回「前缀 + 随机 4 位」。"""
    taken: set[str] = set()

    async def exists(code: str) -> bool:
        return code in taken

    first = await generate_code("My Agent", prefix="agent", exists=exists)
    assert first == "my-agent"
    taken.add(first)
    second = await generate_code("My Agent", prefix="agent", exists=exists)
    assert second == "my-agent-2"
    taken.add(second)
    third = await generate_code("My Agent", prefix="agent", exists=exists)
    assert third == "my-agent-3"

    chinese = await generate_code("智能助手", prefix="agent", exists=exists)
    assert re.fullmatch(r"agent-[0-9a-f]{4}", chinese)
    assert chinese not in taken


async def test_generated_codes_fit_every_code_pattern() -> None:
    """生成结果要对得上所有资源的 code 正则与长度上限。"""
    for source in ("Demo Agent", "x" * 200, "纯中文名", "-"):
        code = await generate_code(source, prefix="llm", exists=lambda _code: _never())
        assert 1 <= len(code) <= 64
        assert WIDE_PATTERN.fullmatch(code), code
        assert SLUG_PATTERN.fullmatch(code), code


async def _never() -> bool:
    """永远「没被占用」。"""
    return False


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
            username=f"cg_{tag}",
            email=f"cg-{tag}@example.com",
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


async def test_llm_endpoint_without_code_generates_one() -> None:
    """LLM 端点只给名字与地址就能建：code 按名称生成。"""
    client = await _client()
    try:
        created = await client.post(
            "/admin/api/llm",
            headers=_headers(client),
            json={
                "name": f"DeepSeek Prod {uuid.uuid4().hex[:4]}",
                "baseUrl": "https://api.example.com/v1",
                "model": "demo-model",
                "apiKey": "sk-test",
            },
        )
        assert created.status_code == 201, created.text
        item = created.json()["item"]
        assert item["code"].startswith("deepseek-prod-")
        assert item["name"].startswith("DeepSeek Prod")
    finally:
        await client.aclose()


async def test_agent_without_code_endpoint_or_model_uses_defaults() -> None:
    """Agent 只给名字与提示词：code 按名生成、端点取默认、模型取端点默认模型。"""
    client = await _client()
    try:
        endpoint = await client.post(
            "/admin/api/llm",
            headers=_headers(client),
            json={
                "code": f"ep-{uuid.uuid4().hex[:6]}",
                "name": "Default endpoint",
                "baseUrl": "https://api.example.com/v1",
                "model": "endpoint-model",
                "apiKey": "sk-test",
                "priority": 1,
            },
        )
        assert endpoint.status_code == 201, endpoint.text

        created = await client.post(
            "/admin/api/agents",
            headers=_headers(client),
            json={"name": "Translation Helper", "systemPrompt": "Translate."},
        )
        assert created.status_code == 201, created.text
        item = created.json()["item"]
        assert item["code"] == "translation-helper"
        assert item["llmEndpointCode"] == endpoint.json()["item"]["code"]
        assert item["model"] == "endpoint-model"

        # 同名再建一个：撞名加后缀，不覆盖。
        again = await client.post(
            "/admin/api/agents",
            headers=_headers(client),
            json={"name": "Translation Helper", "systemPrompt": "Translate."},
        )
        assert again.status_code == 201, again.text
        assert again.json()["item"]["code"] == "translation-helper-2"
    finally:
        await client.aclose()


async def test_skill_mcp_and_workflow_without_code() -> None:
    """技能 / MCP / 工作流不填 code 也能建：分别按名称与初始 Agent 生成。"""
    client = await _client()
    try:
        skill = await client.post(
            "/admin/api/skills",
            headers=_headers(client),
            json={"name": "Summarize Text", "description": "Summarise the input."},
        )
        assert skill.status_code == 201, skill.text
        assert skill.json()["item"]["code"] == "summarize-text"

        mcp = await client.post(
            "/admin/api/mcp",
            headers=_headers(client),
            json={
                "name": "Filesystem Server",
                "transport": "http",
                "url": "https://mcp.example.com/sse",
            },
        )
        assert mcp.status_code == 201, mcp.text
        assert mcp.json()["item"]["code"] == "filesystem-server"

        agent = await client.post(
            "/admin/api/agents",
            headers=_headers(client),
            json={
                "code": f"wf-agent-{uuid.uuid4().hex[:6]}",
                "name": "Workflow Agent",
                "systemPrompt": "hi",
                "model": "m",
            },
        )
        assert agent.status_code == 201, agent.text
        agent_code = agent.json()["item"]["code"]

        workflow = await client.post(
            "/admin/api/workflows",
            headers=_headers(client),
            json={"agentCode": agent_code, "templateId": "single"},
        )
        assert workflow.status_code == 201, workflow.text
        item = workflow.json()["item"]
        assert item["code"]
        assert item["name"] == item["code"]
    finally:
        await client.aclose()