"""撤销删除的归属校验：身份链类型 + 租户（S5）。

``principal_id`` 是 ``AdminUser.id`` 与 ``SuperAdminAccount.id`` 两张表各自从
1 开始的自增主键。过去撤销只比裸整数、也不看快照里的 ``tenant_id``，于是：

- 租户 acme 的 OAuth 管理员（恰好 ``AdminUser#1``）能撤销平台超管
  （恰好 ``SuperAdminAccount#1``）删掉的资源——两个不同自然人共享撤销权；
- 不同租户之间能互相复活被删的资源。

这里钉死：归属按 ``(actor_kind, actor_id)`` 判定，租户级资源还要比对快照
``tenant_id``；存量快照（``actor_kind`` 为空）一律 fail-closed。
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.config.db import SessionLocal
from app.models.base import utcnow
from app.models.agent import Agent
from services.admin_web.deletion import (
    UndoNotAvailable,
    record_deletion,
    undo_deletion,
)
from tests.conftest import authenticate_admin


async def _make_agent(*, tenant_id: str = "acme") -> Agent:
    """建一条 Agent 行（真实表，撤销时由重建逻辑读它）。"""
    async with SessionLocal() as db:
        row = Agent(
            code=f"undo-agent-{uuid.uuid4().hex[:8]}",
            tenant_id=tenant_id,
            name="Undo Agent",
            system_prompt="hi",
            model="fake-model",
            base_url="",
            api_key_cipher="",
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row


async def _delete_with_snapshot(
    row: Agent, *, actor_kind: str, actor_id: int, actor_username: str
) -> int:
    """登记快照后物理删除 Agent 行，返回 `undoId`。"""
    async with SessionLocal() as db:
        entry = await record_deletion(
            db,
            resource_type="agent",
            row=row,
            actor_kind=actor_kind,
            actor_id=actor_id,
            actor_username=actor_username,
        )
        await db.delete(await db.get(Agent, row.id))
        await db.commit()
        return int(entry.id)


@pytest.mark.asyncio
async def test_other_identity_chain_with_same_numeric_id_cannot_undo():
    """不同身份链、相同数字 id 的人不能撤销对方的删除。"""
    row = await _make_agent()
    entry_id = await _delete_with_snapshot(
        row, actor_kind="platform_super_admin", actor_id=1, actor_username="owner"
    )

    async with SessionLocal() as db:
        with pytest.raises(UndoNotAvailable):
            await undo_deletion(
                db,
                entry_id=entry_id,
                actor_kind="oauth_admin",
                actor_id=1,
                actor_username="tenant-admin",
                tenant_id="acme",
            )
    # 快照仍在、资源未被复活。
    async with SessionLocal() as db:
        assert await db.get(Agent, row.id) is None


@pytest.mark.asyncio
async def test_undo_rejects_snapshot_from_another_tenant():
    """租户 A 的管理员不能撤销租户 B 的删除。"""
    row = await _make_agent(tenant_id="tenant-b")
    entry_id = await _delete_with_snapshot(
        row, actor_kind="oauth_admin", actor_id=7, actor_username="admin-a"
    )

    async with SessionLocal() as db:
        with pytest.raises(UndoNotAvailable):
            await undo_deletion(
                db,
                entry_id=entry_id,
                actor_kind="oauth_admin",
                actor_id=7,
                actor_username="admin-a",
                tenant_id="tenant-a",
            )
    async with SessionLocal() as db:
        assert await db.get(Agent, row.id) is None


@pytest.mark.asyncio
async def test_same_actor_and_tenant_can_undo():
    """正常路径不受影响：同一身份链、同一租户的删除者可以撤销。"""
    row = await _make_agent(tenant_id="acme")
    entry_id = await _delete_with_snapshot(
        row, actor_kind="oauth_admin", actor_id=7, actor_username="admin"
    )

    async with SessionLocal() as db:
        resource_type, code = await undo_deletion(
            db,
            entry_id=entry_id,
            actor_kind="oauth_admin",
            actor_id=7,
            actor_username="admin",
            tenant_id="acme",
        )
    assert (resource_type, code) == ("agent", row.code)
    async with SessionLocal() as db:
        assert await db.get(Agent, row.id) is not None


@pytest.mark.asyncio
async def test_legacy_snapshot_without_actor_kind_fails_closed():
    """升级前留下的快照（``actor_kind`` 为空）不可撤销——身份链未知就不放行。"""
    row = await _make_agent(tenant_id="acme")
    async with SessionLocal() as db:
        entry = await record_deletion(
            db,
            resource_type="agent",
            row=row,
            actor_kind="oauth_admin",
            actor_id=7,
            actor_username="admin",
        )
        entry.actor_kind = None
        await db.delete(await db.get(Agent, row.id))
        await db.commit()
        entry_id = int(entry.id)

    async with SessionLocal() as db:
        with pytest.raises(UndoNotAvailable):
            await undo_deletion(
                db,
                entry_id=entry_id,
                actor_kind="oauth_admin",
                actor_id=7,
                actor_username="admin",
                tenant_id="acme",
            )


@pytest.mark.asyncio
async def test_http_undo_enforces_identity_chain_and_tenant():
    """端到端：路由把身份链与租户传给撤销逻辑，跨身份链撤销被拒。"""
    from services.admin_web.app import app as admin_asgi_app
    from app.models.admin_deleted_resource import AdminDeletedResource

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    await authenticate_admin(
        client, platform_super=False, roles=("tenant_admin",), tenant_id="default"
    )
    try:
        session = await client.get("/admin/api/session")
        assert session.status_code == 200, session.text
        principal = session.json()["principal"]
        admin_id = principal["principalId"]

        row = await _make_agent(tenant_id="default")
        async with SessionLocal() as db:
            # 同 id、但记录成另一条身份链（平台超管）的删除快照。
            entry = await record_deletion(
                db,
                resource_type="agent",
                row=row,
                actor_kind="platform_super_admin",
                actor_id=admin_id,
                actor_username="owner",
            )
            await db.delete(await db.get(Agent, row.id))
            await db.commit()
            entry_id = int(entry.id)

        response = await client.post(
            f"/admin/api/undo/{entry_id}",
            headers={"x-csrf-token": client.headers["X-CSRF-Token"]},
            json={},
        )
        assert response.status_code == 400, response.text
        async with SessionLocal() as db:
            assert await db.get(AdminDeletedResource, entry_id) is not None
            assert await db.get(Agent, row.id) is None
    finally:
        await client.aclose()
