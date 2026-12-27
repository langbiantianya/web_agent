"""管理面 JSON API —— 工具配置（V4.22）。

锁住「工具配置」页的四条契约：

1. 目录 = 内置注册表 + MCP 快照，默认全部对智能体可用（没有 ``tool_setting`` 行）；
2. 停用的工具不能再绑给智能体（保存期 400，字段级错误落在 ``tools`` 上）；
3. 仍被智能体引用的工具不能停用（409 ``tool_in_use``）；
4. 所属 MCP 服务器已停用的工具不能单独启用（409 ``tool_unavailable``）。
"""

from __future__ import annotations

import uuid

import httpx
import sqlalchemy as sa

from app.core.crypto import encrypt
from app.models.tool_setting import ToolSetting
from app.repo.agent_repo import agent_repo
from app.repo.llm_endpoint_repo import llm_endpoint_repo
from app.repo.mcp_repo import mcp_server_repo, mcp_tool_repo
from services.admin_web.accounts import (
    create_super_admin_account,
    create_super_admin_session,
)
from services.admin_web.db import AdminSessionLocal
from services.admin_web.notifications import DeliveryResult
from services.admin_web.registry import seed_registry
from services.admin_web.security import (
    super_csrf_cookie_name,
    super_session_cookie_name,
)


def _password_sender():
    """构造总是成功的测试通知器（账号创建要求通知成功）。"""

    async def send(*, username, email, phone, password):
        """报告通知已送达。"""
        return DeliveryResult(email_status="sent", sms_status="skipped")

    return send


async def _client() -> tuple[httpx.AsyncClient, str]:
    """建立带平台超级管理员会话的 ASGI 客户端，并准备一个 LLM 连接。"""
    from services.admin_web.app import app as admin_asgi_app

    tag = uuid.uuid4().hex[:8]
    async with AdminSessionLocal() as db:
        await seed_registry(db)
        account, _ = await create_super_admin_account(
            db,
            username=f"tools_{tag}",
            email=f"tools-{tag}@example.com",
            phone=None,
            owner=False,
            password_sender=_password_sender(),
        )
        token, csrf = await create_super_admin_session(db, account)
        endpoint_code = f"llm-{tag}"
        await llm_endpoint_repo.create(
            db,
            code=endpoint_code,
            name="Test endpoint",
            base_url="https://api.example.com/v1",
            model="test-model",
            api_key_cipher=encrypt("sk-test"),
            priority=100,
            enabled=1,
        )
        await db.commit()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    client.cookies.set(super_session_cookie_name(), token)
    client.cookies.set(super_csrf_cookie_name(), csrf)
    return client, endpoint_code


def _headers(client: httpx.AsyncClient) -> dict[str, str]:
    """取 CSRF 头。"""
    return {"x-csrf-token": client.cookies.get(super_csrf_cookie_name()) or ""}


async def _cleanup(
    client: httpx.AsyncClient,
    endpoint_code: str,
    *,
    agents: tuple[str, ...] = (),
    tools: tuple[str, ...] = (),
    mcp_servers: tuple[str, ...] = (),
) -> None:
    """删掉本次用例造的数据。

    工具开关（``tool_setting``）是全局表，没有租户隔离：用例改过就一定要
    删回「没有行 = 默认启用」，否则会污染后面的其它用例。
    """
    async with AdminSessionLocal() as db:
        for code in agents:
            await agent_repo.delete(db, code)
        for code in mcp_servers:
            await mcp_server_repo.delete(db, code)
        await llm_endpoint_repo.delete(db, endpoint_code)
        for name in tools:
            await db.execute(sa.delete(ToolSetting).where(ToolSetting.name == name))
        await db.commit()
    await client.aclose()


def _agent_body(code: str, endpoint_code: str, *, tools: list[str]) -> dict:
    """建一个最小可用智能体的请求体。"""
    return {
        "code": code,
        "name": "Tool user",
        "systemPrompt": "You are helpful.",
        "llmEndpointCode": endpoint_code,
        "tools": tools,
        "skills": [],
        "responseFormat": "text",
        "enabled": True,
    }


async def test_unauthenticated_list_returns_401_json() -> None:
    """未登录要拿到 401 JSON，而不是 302 跳登录页。"""
    from services.admin_web.app import app as admin_asgi_app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    ) as client:
        response = await client.get("/admin/api/tools")

    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["code"] == "unauthorized"


async def test_toggle_without_csrf_header_is_rejected() -> None:
    """切换工具开关是写操作，必须带 CSRF 头。"""
    client, endpoint_code = await _client()
    try:
        response = await client.post(
            "/admin/api/tools/calc/toggle", json={"enabled": False}
        )
    finally:
        await _cleanup(client, endpoint_code, tools=("calc",))

    assert response.status_code == 403
    assert response.json()["code"] == "invalid_csrf"


async def test_catalog_lists_builtin_tools_and_toggle_round_trip() -> None:
    """目录列出内置工具；开关切换后目录与 Agent 表单候选同步变化。"""
    client, endpoint_code = await _client()
    try:
        listed = await client.get("/admin/api/tools")
        assert listed.status_code == 200
        payload = listed.json()
        assert payload["total"] == len(payload["items"])
        names = [item["name"] for item in payload["items"]]
        assert {"now", "calc", "skill_read"} <= set(names)
        # 内置工具排在 MCP 工具之前（先按注册表、再按快照）。
        calc = next(item for item in payload["items"] if item["name"] == "calc")
        assert calc["source"] == "builtin"
        assert calc["available"] is True
        assert calc["enabled"] is True
        assert calc["parameters"]["type"] == "object"
        assert isinstance(calc["usedBy"], list)

        off = await client.post(
            "/admin/api/tools/calc/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert off.status_code == 200, off.text
        assert off.json()["item"]["enabled"] is False

        agents = await client.get("/admin/api/agents")
        assert agents.status_code == 200
        options = {row["name"]: row for row in agents.json()["options"]["tools"]}
        assert options["calc"]["enabled"] is False
        assert options["calc"]["source"] == "builtin"
        # 表单候选是精简字段，不把参数 Schema 塞进列表响应。
        assert "parameters" not in options["calc"]

        on = await client.post(
            "/admin/api/tools/calc/toggle",
            headers=_headers(client),
            json={"enabled": True},
        )
        assert on.status_code == 200
        assert on.json()["item"]["enabled"] is True

        missing = await client.post(
            "/admin/api/tools/no_such_tool/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert missing.status_code == 404
        assert missing.json()["code"] == "missing"
    finally:
        await _cleanup(client, endpoint_code, tools=("calc",))


async def test_disabled_tool_cannot_be_bound_and_in_use_tool_cannot_be_disabled() -> None:
    """被引用的工具不能停用；停用的工具不能再绑给智能体。"""
    client, endpoint_code = await _client()
    agent_code = f"agent-{uuid.uuid4().hex[:8]}"
    try:
        created = await client.post(
            "/admin/api/agents",
            headers=_headers(client),
            json=_agent_body(agent_code, endpoint_code, tools=["calc"]),
        )
        assert created.status_code == 201, created.text

        blocked = await client.post(
            "/admin/api/tools/calc/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "tool_in_use"

        off = await client.post(
            "/admin/api/tools/now/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert off.status_code == 200

        rejected = await client.post(
            "/admin/api/agents",
            headers=_headers(client),
            json=_agent_body(
                f"agent-{uuid.uuid4().hex[:8]}", endpoint_code, tools=["now"]
            ),
        )
        assert rejected.status_code == 400
        body = rejected.json()
        assert body["code"] == "invalid_input"
        assert "tools" in body["fieldErrors"]

        removed = await client.delete(
            f"/admin/api/agents/{agent_code}", headers=_headers(client)
        )
        assert removed.status_code == 200
        freed = await client.post(
            "/admin/api/tools/calc/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert freed.status_code == 200
        assert freed.json()["item"]["enabled"] is False
        assert freed.json()["item"]["usedBy"] == []
    finally:
        await _cleanup(
            client, endpoint_code, agents=(agent_code,), tools=("now", "calc")
        )


async def test_mcp_tool_availability_follows_server_enabled() -> None:
    """MCP 工具的可用性跟随所属服务器；停用后不能再绑给智能体。"""
    client, endpoint_code = await _client()
    tag = uuid.uuid4().hex[:8]
    server_code = f"toolcat-{tag}"
    tool_name = f"mcp__{server_code}__lookup"
    agent_code = f"agent-{tag}"
    try:
        async with AdminSessionLocal() as db:
            server = await mcp_server_repo.create(
                db,
                code=server_code,
                tenant_id="default",
                name="Tool catalog MCP",
                transport="http",
                url="https://tools.example/mcp",
                enabled=0,
                auth_type="none",
            )
            await mcp_tool_repo.replace_for_server(
                db,
                server.id,
                [
                    {
                        "qualified_name": tool_name,
                        "tool_name": "lookup",
                        "description": "Lookup from MCP",
                        "input_schema": {"type": "object", "properties": {}},
                    }
                ],
            )

        listed = await client.get("/admin/api/tools")
        item = next(row for row in listed.json()["items"] if row["name"] == tool_name)
        assert item["source"] == "mcp"
        assert item["serverCode"] == server_code
        assert item["serverName"] == "Tool catalog MCP"
        assert item["available"] is False
        assert item["enabled"] is True

        refused = await client.post(
            f"/admin/api/tools/{tool_name}/toggle",
            headers=_headers(client),
            json={"enabled": True},
        )
        assert refused.status_code == 409
        assert refused.json()["code"] == "tool_unavailable"

        async with AdminSessionLocal() as db:
            await mcp_server_repo.update(db, server_code, {"enabled": 1})

        enabled_listing = await client.get("/admin/api/tools")
        item = next(
            row
            for row in enabled_listing.json()["items"]
            if row["name"] == tool_name
        )
        assert item["available"] is True

        created = await client.post(
            "/admin/api/agents",
            headers=_headers(client),
            json=_agent_body(agent_code, endpoint_code, tools=[tool_name]),
        )
        assert created.status_code == 201, created.text
        usage = await client.get("/admin/api/tools")
        item = next(row for row in usage.json()["items"] if row["name"] == tool_name)
        assert agent_code in item["usedBy"]

        in_use = await client.post(
            f"/admin/api/tools/{tool_name}/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert in_use.status_code == 409
        assert in_use.json()["code"] == "tool_in_use"

        removed = await client.delete(
            f"/admin/api/agents/{agent_code}", headers=_headers(client)
        )
        assert removed.status_code == 200
        disabled = await client.post(
            f"/admin/api/tools/{tool_name}/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert disabled.status_code == 200
        assert disabled.json()["item"]["enabled"] is False

        rejected = await client.post(
            "/admin/api/agents",
            headers=_headers(client),
            json=_agent_body(
                f"agent-{uuid.uuid4().hex[:8]}", endpoint_code, tools=[tool_name]
            ),
        )
        assert rejected.status_code == 400
        assert "tools" in rejected.json()["fieldErrors"]
    finally:
        await _cleanup(
            client,
            endpoint_code,
            agents=(agent_code,),
            tools=(tool_name,),
            mcp_servers=(server_code,),
        )

async def test_studio_tools_listed_and_follow_studio_availability() -> None:
    """studio 代码执行类工具（V4.23）：不可用时**列出但置灰**，可用时能绑给智能体。

    管理端和客户端进程同一份判断：``OPTIONAL_TOOLS`` 只有在 studio 就绪时才
    注册进 ``TOOL_REGISTRY``。工具目录始终把这两样列出来（``source=studio``），
    但 ``available`` 反映真实状态——不可用时既不能启用，也不能绑给智能体。
    """
    from app.core.tools import set_optional_tools_enabled

    client, endpoint_code = await _client()
    tag = uuid.uuid4().hex[:8]
    agent_code = f"agent-{tag}"
    try:
        # ---- studio 未就绪（默认：可选工具未注册）----
        listed = await client.get("/admin/api/tools")
        assert listed.status_code == 200
        items = {row["name"]: row for row in listed.json()["items"]}
        for name in ("skill_exec", "run_code"):
            assert name in items, items.keys()
            assert items[name]["source"] == "studio"
            assert items[name]["available"] is False
            assert items[name]["enabled"] is True

        refused = await client.post(
            "/admin/api/tools/run_code/toggle",
            headers=_headers(client),
            json={"enabled": True},
        )
        assert refused.status_code == 409
        assert refused.json()["code"] == "tool_unavailable"
        assert "studio" in refused.json()["message"]

        rejected = await client.post(
            "/admin/api/agents",
            headers=_headers(client),
            json=_agent_body(agent_code, endpoint_code, tools=["run_code"]),
        )
        assert rejected.status_code == 400
        assert "tools" in rejected.json()["fieldErrors"]

        # ---- studio 就绪（可选工具已注册）----
        set_optional_tools_enabled(True)
        listed = await client.get("/admin/api/tools")
        items = {row["name"]: row for row in listed.json()["items"]}
        assert items["run_code"]["available"] is True
        assert items["skill_exec"]["available"] is True

        created = await client.post(
            "/admin/api/agents",
            headers=_headers(client),
            json=_agent_body(
                agent_code, endpoint_code, tools=["run_code", "skill_exec", "calc"]
            ),
        )
        assert created.status_code == 201, created.text
        assert created.json()["item"]["tools"] == ["run_code", "skill_exec", "calc"]

        agents = await client.get("/admin/api/agents")
        options = {row["name"]: row for row in agents.json()["options"]["tools"]}
        assert options["run_code"]["source"] == "studio"
        assert options["run_code"]["available"] is True
        assert options["run_code"]["enabled"] is True

        usage = await client.get("/admin/api/tools")
        usage_items = {row["name"]: row for row in usage.json()["items"]}
        assert agent_code in usage_items["run_code"]["usedBy"]

        in_use = await client.post(
            "/admin/api/tools/run_code/toggle",
            headers=_headers(client),
            json={"enabled": False},
        )
        assert in_use.status_code == 409
        assert in_use.json()["code"] == "tool_in_use"
    finally:
        set_optional_tools_enabled(False)
        async with AdminSessionLocal() as db:
            await agent_repo.delete(db, agent_code)
            await db.commit()
        await _cleanup(client, endpoint_code, tools=("run_code", "skill_exec"))
