"""MCP OAuth machine identity, encrypted token cache and tenant isolation."""

from __future__ import annotations

import gc
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest

from app.config.db import SessionLocal
from app.core.crypto import decrypt, encrypt
from app.core.mcp import oauth
from app.core.mcp.transport import http_headers
from app.models.base import utcnow
from app.repo.mcp_repo import mcp_server_repo
from tests.conftest import admin_api_app, authenticate_admin

ADMIN_HEADERS: dict[str, str] = {}


@pytest.fixture
async def client():
    """Real FastAPI app over ASGI transport."""
    app = admin_api_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", timeout=30
        ) as value:
            await authenticate_admin(value)
            yield value


async def _create_oauth_server(client, code: str) -> None:
    """Register a valid OAuth machine-identity server."""
    response = await client.post(
        "/api/mcp/servers",
        headers=ADMIN_HEADERS,
        json={
            "code": code,
            "transport": "http",
            "url": "https://mcp.example.com/mcp",
            "auth_type": "oauth_client_credentials",
            "oauth_token_url": "https://auth.example.com/oauth/token",
            "oauth_revocation_url": "https://auth.example.com/oauth/revoke",
            "oauth_client_id": "machine-client",
            "oauth_client_secret": "super-secret-value",
            "oauth_scopes": ["mcp.read", "mcp.write"],
        },
    )
    assert response.status_code == 201, response.text
    assert "super-secret-value" not in response.text
    body = response.json()
    assert body["auth_type"] == "oauth_client_credentials"
    assert body["oauth_configured"] is True


async def test_oauth_secret_is_encrypted_and_only_reported_as_configured(client):
    """OAuth secret must never be stored or returned as plaintext."""
    code = "oauthapi"
    await _create_oauth_server(client, code)
    async with SessionLocal() as db:
        server = await mcp_server_repo.get_by_code(db, code)
        assert server is not None
        assert server.oauth_client_secret_cipher
        assert "super-secret-value" not in server.oauth_client_secret_cipher
        assert decrypt(server.oauth_client_secret_cipher) == "super-secret-value"
        assert server.tenant_id == "default"


async def test_oauth_token_is_cached_encrypted_and_refreshable(client, monkeypatch):
    """Access token is encrypted at rest and reused until expiry."""
    code = "oauthcache"
    await _create_oauth_server(client, code)
    calls = 0

    async def fake_token_request(server):
        """Return a deterministic token and count refresh requests."""
        nonlocal calls
        calls += 1
        return {"access_token": f"token-{calls}", "expires_in": 3600}

    monkeypatch.setattr(oauth, "_request_token", fake_token_request)
    async with SessionLocal() as db:
        server = await mcp_server_repo.get_by_code(db, code)
        assert server is not None
        assert await oauth.access_token(server) == "token-1"
        assert await oauth.access_token(server) == "token-1"
        assert calls == 1
        stored = await mcp_server_repo.get_by_code(db, code)
        assert stored is not None
        assert stored.oauth_access_token_cipher
        assert "token-1" not in stored.oauth_access_token_cipher
        assert decrypt(stored.oauth_access_token_cipher) == "token-1"


async def test_http_headers_inject_bearer_without_leaking_static_auth(client, monkeypatch):
    """OAuth token replaces static Authorization while other headers remain."""
    code = "oauthheaders"
    await _create_oauth_server(client, code)
    async with SessionLocal() as db:
        server = await mcp_server_repo.get_by_code(db, code)
        assert server is not None
        server.headers = {"X-Tenant": encrypt("blue")}

    async def fake_access(_server):
        """Return a deterministic bearer token."""
        return "access-xyz"

    monkeypatch.setattr(oauth, "access_token", fake_access)
    headers = await http_headers(server)
    assert headers["Authorization"] == "Bearer access-xyz"
    assert headers["X-Tenant"] == "blue"


async def test_revoke_clears_local_tokens_without_remote_endpoint(client):
    """Local revocation must still work when provider has no revocation endpoint."""
    code = "oauthrevoke"
    await _create_oauth_server(client, code)
    async with SessionLocal() as db:
        server = await mcp_server_repo.get_by_code(db, code)
        assert server is not None
        server.oauth_access_token_cipher = encrypt("temporary")
        server.oauth_refresh_token_cipher = encrypt("refresh")
        server.oauth_revocation_url = None
        await db.commit()
        await oauth.revoke(server)
        refreshed = await mcp_server_repo.get_by_code(db, code)
        assert refreshed is not None
        assert refreshed.oauth_access_token_cipher is None
        assert refreshed.oauth_refresh_token_cipher is None


async def test_oauth_requires_token_url_client_and_secret(client):
    """OAuth without all machine-identity fields is rejected before storage."""
    response = await client.post(
        "/api/mcp/servers",
        headers=ADMIN_HEADERS,
        json={
            "code": "oauthmissing",
            "transport": "http",
            "url": "https://mcp.example.com/mcp",
            "auth_type": "oauth_client_credentials",
        },
    )
    assert response.status_code == 400
    assert "oauth_token_url" in response.text


async def test_refresh_token_rejection_falls_back_to_client_credentials(
    client, monkeypatch
):
    """refresh_token 被拒绝（invalid_grant）→ 清缓存并回落 client_credentials（I9）。"""
    code = "oauthfallback"
    await _create_oauth_server(client, code)
    async with SessionLocal() as db:
        server = await mcp_server_repo.get_by_code(db, code)
        assert server is not None
        server.oauth_access_token_cipher = encrypt("expired-access")
        server.oauth_refresh_token_cipher = encrypt("stale-refresh")
        server.oauth_expires_at = utcnow() - timedelta(hours=1)
        await db.commit()

        grants: list[str | None] = []

        async def fake_request_token(server_, *, client=None, grant_type=None):  # noqa: ARG001
            grants.append(grant_type)
            if grant_type is None:
                raise oauth._TokenEndpointError(
                    "OAuth token endpoint 返回 400：invalid_grant"
                )
            assert grant_type == "client_credentials"
            return {"access_token": "fresh-token", "expires_in": 3600}

        monkeypatch.setattr(oauth, "_request_token", fake_request_token)
        assert await oauth.access_token(server) == "fresh-token"
        assert grants == [None, "client_credentials"]
        assert server.oauth_refresh_token_cipher is None

    async with SessionLocal() as check_db:
        stored = await mcp_server_repo.get_by_code(check_db, code)
        assert stored is not None
        assert decrypt(stored.oauth_access_token_cipher) == "fresh-token"
        # 失效的 refresh token 已从库里清掉，不会再被拿去刷。
        assert stored.oauth_refresh_token_cipher is None


async def test_refresh_token_network_failure_does_not_fall_back_or_clear(
    client, monkeypatch
):
    """token endpoint 不可达（不是拒绝）时不回落、也不清掉 refresh token（I9）。"""
    code = "oauthnetfail"
    await _create_oauth_server(client, code)
    async with SessionLocal() as db:
        server = await mcp_server_repo.get_by_code(db, code)
        assert server is not None
        server.oauth_access_token_cipher = encrypt("expired-access")
        server.oauth_refresh_token_cipher = encrypt("still-valid-refresh")
        server.oauth_expires_at = utcnow() - timedelta(hours=1)
        await db.commit()

        calls: list[str | None] = []

        async def fake_request_token(server_, *, client=None, grant_type=None):  # noqa: ARG001
            calls.append(grant_type)
            raise oauth.McpOAuthError("请求 OAuth token 失败：连接被拒绝")

        monkeypatch.setattr(oauth, "_request_token", fake_request_token)
        with pytest.raises(oauth.McpOAuthError):
            await oauth.access_token(server)
        assert calls == [None]
        assert server.oauth_refresh_token_cipher is not None


async def test_refresh_fallback_failure_keeps_refresh_token(client, monkeypatch):
    """回落 client_credentials 也失败时保留 refresh token，等配置修正后还能用。"""
    code = "oauthfallbackfail"
    await _create_oauth_server(client, code)
    async with SessionLocal() as db:
        server = await mcp_server_repo.get_by_code(db, code)
        assert server is not None
        server.oauth_access_token_cipher = encrypt("expired-access")
        server.oauth_refresh_token_cipher = encrypt("stale-refresh")
        server.oauth_expires_at = utcnow() - timedelta(hours=1)
        await db.commit()

        calls: list[str | None] = []

        async def fake_request_token(server_, *, client=None, grant_type=None):  # noqa: ARG001
            calls.append(grant_type)
            if grant_type is None:
                raise oauth._TokenEndpointError("OAuth token endpoint 返回 400")
            raise oauth._TokenEndpointError("OAuth token endpoint 返回 401：invalid_client")

        monkeypatch.setattr(oauth, "_request_token", fake_request_token)
        with pytest.raises(oauth._TokenEndpointError):
            await oauth.access_token(server)
        assert calls == [None, "client_credentials"]
        assert server.oauth_refresh_token_cipher is not None

    async with SessionLocal() as check_db:
        stored = await mcp_server_repo.get_by_code(check_db, code)
        assert stored is not None
        assert decrypt(stored.oauth_refresh_token_cipher) == "stale-refresh"


def test_lock_registry_releases_unused_locks():
    """令牌刷新锁随引用回收，不会每见一台服务器就永久留一条（I9）。"""
    oauth._LOCKS.clear()  # noqa: SLF001
    lock = oauth._lock_for("tenant-x", "server-x")
    assert oauth._lock_for("tenant-x", "server-x") is lock
    del lock
    gc.collect()
    assert ("tenant-x", "server-x") not in oauth._LOCKS  # noqa: SLF001


async def test_mcp_servers_are_isolated_by_admin_tenant(client):
    """A MCP server created in one tenant is invisible to another tenant."""
    suffix = uuid4().hex[:8]
    tenant = f"tenant-{suffix}"
    tenant_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_api_app()),
        base_url="http://test",
        timeout=30,
    )
    await authenticate_admin(
        tenant_client,
        tenant_id=tenant,
        platform_super=False,
        roles=("tenant_admin",),
    )
    code = f"tenantmcp{suffix}"
    try:
        created = await tenant_client.post(
            "/api/mcp/servers",
            json={
                "code": code,
                "transport": "http",
                "url": "https://mcp.example.com/mcp",
            },
        )
        assert created.status_code == 201, created.text
        assert created.json()["tenant_id"] == tenant
        assert (
            await client.get(f"/api/mcp/servers/{code}")
        ).status_code == 404
        listing = await client.get("/api/mcp/servers")
        assert code not in {item["code"] for item in listing.json()}
    finally:
        await tenant_client.aclose()


