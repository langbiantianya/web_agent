"""设计审查第二批后半（I13–I19）的回归测试。

覆盖：

- I13：平台超管可用 ``?tenantId=`` 切到非默认租户读写资源；租户管理员越权
  指定其他租户被 403，非法租户标识 400；
- I14：映射 PUT 是部分更新，只传 ``roleCode`` 不会停用，只传 ``enabled``
  不会清空目标角色；
- I15：六个启停端点必须显式传 ``enabled``，字符串 ``"false"`` / ``"0"``
  按停用处理；
- I16：删除冲突回滚后，被拒绝的审计记录仍通过独立会话落库；
- I17：未捕获异常返回统一 500 错误形状且不泄漏异常细节；
- I19：摘要压缩在事务外调用 LLM，水位写回带 CAS，不覆盖并发高水位。

I11 / I12 的用例在各自的测试文件里；I18 的租约 CAS 用例在
``tests/test_redis_degradation.py``。
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import encrypt
from app.models.admin_control import (
    AdminAuditEvent,
    SuperAdminAccount,
    SuperAdminSession,
)
from app.models.conversation import Conversation
from app.models.message import Message
from app.models.oauth import OAuthProvider
from app.models.user import AppUser
from app.repo.agent_repo import agent_repo
from app.repo.conversation_repo import conversation_repo
from app.repo.llm_endpoint_repo import llm_endpoint_repo
from services.admin_web.accounts import (
    create_super_admin_account,
    create_super_admin_session,
    ensure_owner_super_admin,
)
from services.admin_web.db import AdminSessionLocal
from services.admin_web.notifications import DeliveryResult
from services.admin_web.registry import seed_registry
from services.admin_web.security import (
    super_csrf_cookie_name,
    super_session_cookie_name,
)
from tests.conftest import authenticate_admin

pytestmark = pytest.mark.asyncio


def _password_sender():
    """构造总是成功的测试通知器。"""

    async def send(*, username, email, phone, password):
        """报告通知已送达。"""
        return DeliveryResult(email_status="sent", sms_status="skipped")

    return send


async def _super_client() -> httpx.AsyncClient:
    """建立带平台超级管理员会话的 ASGI 客户端。"""
    from services.admin_web.app import app as admin_asgi_app

    tag = uuid.uuid4().hex[:8]
    async with AdminSessionLocal() as db:
        await seed_registry(db)
        account, _ = await create_super_admin_account(
            db,
            username=f"review_{tag}",
            email=f"review-{tag}@example.com",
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


@asynccontextmanager
async def _owner_client():
    """建立带 owner 平台超管会话的客户端，退出时清理 owner。"""
    from services.admin_web.app import app as admin_asgi_app

    async with AdminSessionLocal() as db:
        await seed_registry(db)
        await ensure_owner_super_admin(db)
        owner = await db.scalar(
            sa.select(SuperAdminAccount).where(
                SuperAdminAccount.owner_slot == "superAdmin"
            )
        )
        token, csrf = await create_super_admin_session(db, owner)
        await db.commit()
    previous_sender = admin_asgi_app.state.admin_password_sender
    admin_asgi_app.state.admin_password_sender = _password_sender()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    client.cookies.set(super_session_cookie_name(), token)
    client.cookies.set(super_csrf_cookie_name(), csrf)
    try:
        yield client
    finally:
        await client.aclose()
        admin_asgi_app.state.admin_password_sender = previous_sender
        async with AdminSessionLocal() as db:
            owner = await db.scalar(
                sa.select(SuperAdminAccount).where(
                    SuperAdminAccount.owner_slot == "superAdmin"
                )
            )
            if owner is not None:
                await db.execute(
                    sa.delete(SuperAdminSession).where(
                        SuperAdminSession.account_id == owner.id
                    )
                )
                await db.delete(owner)
                await db.commit()


# ----------------------------------------------------------------- I13 租户范围


async def test_super_admin_scopes_resource_endpoints_by_tenant_query() -> None:
    """超管带 ``?tenantId=`` 可读写非默认租户的 Agent；缺省仍是默认租户。"""
    client = await _super_client()
    tag = uuid.uuid4().hex[:8]
    endpoint_code = f"llm-{tag}"
    agent_code = f"agent-{tag}"
    async with AdminSessionLocal() as db:
        await llm_endpoint_repo.create(
            db,
            code=endpoint_code,
            name="Tenant test endpoint",
            base_url="https://api.example.com/v1",
            model="test-model",
            api_key_cipher=encrypt("sk-test"),
            priority=100,
            enabled=1,
        )
        await db.commit()
    try:
        created = await client.post(
            "/admin/api/agents?tenantId=acme",
            headers=_headers(client),
            json={
                "code": agent_code,
                "name": "Acme Agent",
                "systemPrompt": "acme",
                "llmEndpointCode": endpoint_code,
                "enabled": True,
            },
        )
        assert created.status_code == 201, created.text

        # 默认租户列表看不到 acme 的 Agent；带 tenantId 才看得到。
        default_list = await client.get("/admin/api/agents")
        assert default_list.status_code == 200, default_list.text
        assert agent_code not in {
            row["code"] for row in default_list.json()["items"]
        }
        acme_list = await client.get("/admin/api/agents?tenantId=acme")
        assert acme_list.status_code == 200, acme_list.text
        assert agent_code in {row["code"] for row in acme_list.json()["items"]}

        # 非法租户标识是 400 而不是 403。
        invalid = await client.get("/admin/api/agents?tenantId=not%20valid!")
        assert invalid.status_code == 400, invalid.text
        assert invalid.json()["code"] == "invalid_input"

        # 超管也能带 tenantId 删除非默认租户的资源。
        removed = await client.delete(
            f"/admin/api/agents/{agent_code}?tenantId=acme",
            headers=_headers(client),
        )
        assert removed.status_code == 200, removed.text
        assert removed.json()["ok"] is True
    finally:
        async with AdminSessionLocal() as db:
            await llm_endpoint_repo.delete(db, endpoint_code)
            await db.commit()
        await client.aclose()


async def test_tenant_admin_cannot_switch_tenant_via_query() -> None:
    """租户管理员显式指定别的租户 → 403 forbidden。"""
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
        await authenticate_admin(
            client,
            tenant_id="tenant-a",
            platform_super=False,
            roles=("tenant_admin",),
        )
        denied = await client.get("/admin/api/agents?tenantId=tenant-b")
        assert denied.status_code == 403, denied.text
        assert denied.json()["code"] == "forbidden"

        own = await client.get("/admin/api/agents")
        assert own.status_code == 200, own.text
    finally:
        await client.aclose()


# -------------------------------------------------------- I14 映射 PUT 部分更新


async def test_mapping_put_is_partial_update() -> None:
    """只传 roleCode 保持 enabled；只传 enabled 保持 roleCode。"""
    client = await _super_client()
    tag = uuid.uuid4().hex[:8]
    role_a = f"role_a_{tag}"
    role_b = f"role_b_{tag}"
    mapping_id: int | None = None
    provider_id: int | None = None
    try:
        for role_code in (role_a, role_b):
            created_role = await client.post(
                "/admin/api/access/roles",
                headers=_headers(client),
                json={"code": role_code, "permissions": ["agent.read"]},
            )
            assert created_role.status_code == 201, created_role.text

        async with AdminSessionLocal() as db:
            provider = OAuthProvider(
                tenant_id="default",
                code=f"idp-{tag}",
                display_name="Partial Update IdP",
                issuer=f"https://partial-{tag}.example",
                client_id=f"client-{tag}",
                admin_login_enabled=1,
                enabled=1,
            )
            db.add(provider)
            await db.commit()
            await db.refresh(provider)
            provider_id = provider.id

        created = await client.post(
            "/admin/api/access/mappings",
            headers=_headers(client),
            json={
                "providerId": provider_id,
                "claimName": "groups",
                "externalValue": "ops",
                "roleCode": role_a,
            },
        )
        assert created.status_code == 201, created.text
        item = created.json()["item"]
        mapping_id = item["id"]
        assert item["enabled"] is True

        # 只改目标角色：enabled 不能被静默改成 False。
        only_role = await client.put(
            f"/admin/api/access/mappings/{mapping_id}",
            headers=_headers(client),
            json={"roleCode": role_b},
        )
        assert only_role.status_code == 200, only_role.text
        assert only_role.json()["item"]["roleCode"] == role_b
        assert only_role.json()["item"]["enabled"] is True

        # 只停用：roleCode 不能被清空、也不能 400。
        only_enabled = await client.put(
            f"/admin/api/access/mappings/{mapping_id}",
            headers=_headers(client),
            json={"enabled": "false"},
        )
        assert only_enabled.status_code == 200, only_enabled.text
        assert only_enabled.json()["item"]["enabled"] is False
        assert only_enabled.json()["item"]["roleCode"] == role_b

        # 两者都缺省：保持原值。
        noop = await client.put(
            f"/admin/api/access/mappings/{mapping_id}",
            headers=_headers(client),
            json={},
        )
        assert noop.status_code == 200, noop.text
        assert noop.json()["item"]["enabled"] is False
        assert noop.json()["item"]["roleCode"] == role_b

        # 显式传空的 roleCode 仍应被拒绝。
        bad_role = await client.put(
            f"/admin/api/access/mappings/{mapping_id}",
            headers=_headers(client),
            json={"roleCode": ""},
        )
        assert bad_role.status_code == 400, bad_role.text
        assert bad_role.json()["code"] == "invalid_input"
    finally:
        if mapping_id is not None:
            await client.delete(
                f"/admin/api/access/mappings/{mapping_id}",
                headers=_headers(client),
            )
        if provider_id is not None:
            async with AdminSessionLocal() as db:
                provider_row = await db.get(OAuthProvider, provider_id)
                if provider_row is not None:
                    await db.delete(provider_row)
                    await db.commit()
        await client.aclose()


# ------------------------------------------------------ I15 启停端点布尔解析


async def test_toggle_endpoints_require_enabled_and_parse_string_false() -> None:
    """六个 toggle 都拒绝缺省 enabled，并把 ``"false"`` / ``"0"`` 当停用。"""
    client = await _super_client()
    tag = uuid.uuid4().hex[:8]
    llm_code = f"llm-{tag}"
    toggle_llm_code = f"llm-toggle-{tag}"
    agent_code = f"agent-{tag}"
    wf_agent_code = f"agent-wf-{tag}"
    mcp_code = f"mcp-{tag}"
    workflow_code = f"wf-{tag}"
    provider_code = f"op-{tag}"
    try:
        async with AdminSessionLocal() as db:
            await llm_endpoint_repo.create(
                db,
                code=llm_code,
                name="Agent endpoint",
                base_url="https://api.example.com/v1",
                model="test-model",
                api_key_cipher=encrypt("sk-test"),
                priority=100,
                enabled=1,
            )
            await llm_endpoint_repo.create(
                db,
                code=toggle_llm_code,
                name="Toggle endpoint",
                base_url="https://api.example.com/v1",
                model="test-model",
                api_key_cipher=encrypt("sk-test"),
                priority=100,
                enabled=1,
            )
            for code, name in (
                (agent_code, "Toggle Agent"),
                (wf_agent_code, "Workflow Entry Agent"),
            ):
                await agent_repo.create(
                    db,
                    code=code,
                    tenant_id="default",
                    name=name,
                    description="",
                    system_prompt="hi",
                    model="test-model",
                    llm_endpoint_code=llm_code,
                    base_url="",
                    api_key_cipher="",
                    tools=[],
                    skills=[],
                    enabled=1,
                )
            await db.commit()

        mcp_created = await client.post(
            "/admin/api/mcp",
            headers=_headers(client),
            json={
                "code": mcp_code,
                "name": "Toggle MCP",
                "transport": "http",
                "url": "https://mcp.example.com/mcp",
                "timeoutSec": 30,
            },
        )
        assert mcp_created.status_code == 201, mcp_created.text

        provider_created = await client.post(
            "/admin/api/oauth-providers",
            headers=_headers(client),
            json={
                "code": provider_code,
                "displayName": "Toggle Provider",
                "issuer": "https://id.example.com",
                "clientId": "client-1",
                "clientSecret": "s3cret-value",
            },
        )
        assert provider_created.status_code == 201, provider_created.text

        workflow_created = await client.post(
            "/admin/api/workflows",
            headers=_headers(client),
            json={
                "code": workflow_code,
                "name": "Toggle Workflow",
                "agentCode": wf_agent_code,
                "enabled": True,
            },
        )
        assert workflow_created.status_code == 201, workflow_created.text

        endpoints = [
            ("/admin/api/tools/calc/toggle", "calc"),
            (f"/admin/api/llm/{toggle_llm_code}/toggle", toggle_llm_code),
            (f"/admin/api/agents/{agent_code}/toggle", agent_code),
            (f"/admin/api/mcp/{mcp_code}/toggle", mcp_code),
            (f"/admin/api/workflows/{workflow_code}/toggle", workflow_code),
            (f"/admin/api/oauth-providers/{provider_code}/toggle", provider_code),
        ]
        for path, label in endpoints:
            # 缺省 enabled → 400（区分「未传」与「false」，不静默改状态）。
            missing = await client.post(
                path, headers=_headers(client), json={}
            )
            assert missing.status_code == 400, f"{label}: {missing.text}"
            assert missing.json()["code"] == "invalid_input", label

            # 字符串 "false" / "0" 必须表示停用。
            disabled = await client.post(
                path, headers=_headers(client), json={"enabled": "false"}
            )
            assert disabled.status_code == 200, f"{label}: {disabled.text}"
            assert disabled.json()["item"]["enabled"] is False, label

            zero = await client.post(
                path, headers=_headers(client), json={"enabled": "0"}
            )
            assert zero.status_code == 200, f"{label}: {zero.text}"
            assert zero.json()["item"]["enabled"] is False, label
    finally:
        async with AdminSessionLocal() as db:
            await llm_endpoint_repo.delete(db, llm_code)
            await llm_endpoint_repo.delete(db, toggle_llm_code)
            await db.commit()
        await client.aclose()


# ---------------------------------------------------- I16 失败路径审计留痕


async def test_denied_platform_admin_delete_is_audited_after_rollback(
    monkeypatch,
) -> None:
    """删除冲突 rollback 后，denied 审计仍通过独立会话留在库里。"""
    async with _owner_client() as client:
        tag = uuid.uuid4().hex[:8]
        created = await client.post(
            "/admin/api/platform-admins",
            headers=_headers(client),
            json={
                "username": f"helper_{tag}",
                "email": f"helper-{tag}@example.com",
                "phone": "",
            },
        )
        assert created.status_code == 201, created.text
        account_id = created.json()["item"]["id"]

        original_delete = AsyncSession.delete

        async def _fail_delete(self, instance, *args, **kwargs):
            if isinstance(instance, SuperAdminAccount) and instance.id == account_id:
                raise sa.exc.IntegrityError(
                    "DELETE", {}, Exception("模拟账号仍被引用")
                )
            return await original_delete(self, instance, *args, **kwargs)

        monkeypatch.setattr(AsyncSession, "delete", _fail_delete)

        removed = await client.delete(
            f"/admin/api/platform-admins/{account_id}",
            headers=_headers(client),
        )
        assert removed.status_code == 409, removed.text
        assert removed.json()["code"] == "in_use"

        async with AdminSessionLocal() as db:
            rows = list(
                await db.scalars(
                    sa.select(AdminAuditEvent).where(
                        AdminAuditEvent.action == "platform_admin.account.delete",
                        AdminAuditEvent.target_id == str(account_id),
                    )
                )
            )
        # 同事务写的 success 审计随 rollback 消失；独立会话补写的 denied 还在。
        assert [row.outcome for row in rows] == ["denied"], [
            (row.outcome, row.detail) for row in rows
        ]


# ---------------------------------------------------- I17 未捕获异常兜底


async def test_unhandled_exception_returns_unified_internal_error() -> None:
    """未捕获异常返回统一 500 JSON，且不泄漏异常文本/堆栈。"""
    from fastapi import FastAPI

    from app.api.error_handlers import register_error_handlers

    app = FastAPI()
    register_error_handlers(app)

    @app.get("/boom")
    async def boom():
        raise RuntimeError("secret-detail-should-not-leak")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        response = await client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {
        "code": "internal_error",
        "message": "服务内部错误",
    }
    assert "secret-detail-should-not-leak" not in response.text
    assert "Traceback" not in response.text


# ------------------------------------------------ I19 摘要压缩事务与水位 CAS


async def _make_conversation(db, count: int = 6) -> tuple[Conversation, list[Message]]:
    """造一个带多条已完成消息的会话。"""
    user = AppUser(
        id=str(uuid.uuid4()),
        tenant_id="default",
        username=f"compact_{uuid.uuid4().hex[:8]}",
        status="active",
    )
    db.add(user)
    await db.flush()
    conv = Conversation(
        session_id=f"s-{uuid.uuid4().hex[:10]}",
        tenant_id="default",
        owner_user_id=user.id,
        workflow_id=1,
    )
    db.add(conv)
    await db.flush()
    messages: list[Message] = []
    for index in range(count):
        message = Message(
            conversation_id=conv.id,
            role="user",
            content=f"消息 {index}",
            status="done",
            token_count=100,
        )
        db.add(message)
        await db.flush()
        messages.append(message)
    await db.commit()
    return conv, messages


def _configure_compaction(monkeypatch) -> None:
    """把压缩阈值调低，让 6 条消息必然触发摘要。"""
    from app.config.settings import settings

    monkeypatch.setattr(settings, "context_compact_enabled", True)
    monkeypatch.setattr(settings, "context_compact_trigger_tokens", 100)
    monkeypatch.setattr(settings, "context_compact_keep_tokens", 100)
    monkeypatch.setattr(settings, "context_max_messages", 20)


async def test_summary_is_generated_outside_transaction_and_written(
    db, monkeypatch
) -> None:
    """LLM 摘要调用发生时没有打开事务；写回成功推进水位。"""
    from app.core import context_compaction

    conv, messages = await _make_conversation(db, 6)
    _configure_compaction(monkeypatch)
    observed: dict[str, object] = {}

    async def _fake_summarize(agent, previous, old_messages, **kwargs):
        observed["in_transaction"] = db.in_transaction()
        observed["old_count"] = len(old_messages)
        return "新的滚动摘要"

    monkeypatch.setattr(context_compaction, "_summarize", _fake_summarize)

    summary, upto = await context_compaction.compact_if_needed(
        db,
        conversation_id=conv.id,
        summary="",
        upto_id=0,
        summary_agent=object(),
        hub=None,
        run_id=1,
        is_cancelled=lambda: False,
    )

    assert observed["in_transaction"] is False, "摘要 LLM 调用时事务仍开着"
    assert observed["old_count"] == 5
    assert summary == "新的滚动摘要"
    assert upto == messages[-2].id

    state = await conversation_repo.get_summary_state(db, conv.id)
    assert state == ("新的滚动摘要", messages[-2].id)


async def test_concurrent_higher_watermark_is_not_overwritten(db, monkeypatch) -> None:
    """摘要期间并发压缩推进了更高水位：CAS 失败，保留高水位与并发摘要。"""
    from app.config.db import SessionLocal
    from app.core import context_compaction

    conv, messages = await _make_conversation(db, 6)
    _configure_compaction(monkeypatch)

    async def _fake_summarize(agent, previous, old_messages, **kwargs):
        # 模拟另一个 run 在本次 LLM 调用期间提交了更高水位。
        async with SessionLocal() as other:
            written = await conversation_repo.update_context_summary_cas(
                other,
                conv.id,
                summary="并发的高水位摘要",
                upto_id=messages[-1].id,
            )
            assert written is True
        return "落后的旧摘要"

    monkeypatch.setattr(context_compaction, "_summarize", _fake_summarize)

    summary, upto = await context_compaction.compact_if_needed(
        db,
        conversation_id=conv.id,
        summary="",
        upto_id=0,
        summary_agent=object(),
        hub=None,
        run_id=2,
        is_cancelled=lambda: False,
    )

    # 不覆盖、不回退：返回库里的高水位摘要。
    assert summary == "并发的高水位摘要"
    assert upto == messages[-1].id
    state = await conversation_repo.get_summary_state(db, conv.id)
    assert state == ("并发的高水位摘要", messages[-1].id)
