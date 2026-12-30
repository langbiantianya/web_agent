"""模拟 SSO（V4.31）：固定账号登录、会话建立与「默认关闭」的边界。"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import func, select

from app.config.db import SessionLocal
from app.config.settings import settings
from app.core.mock_sso import (
    MOCK_PROVIDER_CODE,
    credentials_match,
    mock_sso_enabled,
    provision_mock_user,
)
from app.core.user_auth import csrf_cookie_name, session_cookie_name
from app.main import create_app
from app.models.user import AppUser


def _client() -> httpx.AsyncClient:
    """构造不自动跟随重定向的 ASGI 测试客户端。"""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()),
        base_url="http://test",
        follow_redirects=False,
    )


@pytest.fixture
def mock_sso_on(monkeypatch):
    """打开模拟 SSO，并把固定账号口令钉成默认值 user01 / 666666。"""
    monkeypatch.setattr(settings, "mock_sso_enabled", True)
    monkeypatch.setattr(settings, "mock_sso_username", "user01")
    monkeypatch.setattr(settings, "mock_sso_password", "666666")


def test_mock_sso_is_off_by_default():
    """默认配置下模拟 SSO 必须关闭——固定口令是公开值。"""
    assert settings.mock_sso_enabled is False
    assert settings.mock_sso_username == "user01"
    assert settings.mock_sso_password == "666666"
    assert mock_sso_enabled() is False


def test_credentials_match_requires_both_parts():
    """账号与口令都要对，只对一半不算通过。"""
    assert credentials_match("user01", "666666") is True
    assert credentials_match("user01", "wrong") is False
    assert credentials_match("user02", "666666") is False


async def test_providers_hide_mock_when_disabled():
    """关闭时登录供应商列表里没有 mock 项。"""
    async with _client() as client:
        resp = await client.get("/api/auth/providers")
    assert resp.status_code == 200
    assert all(item["kind"] != "mock" for item in resp.json())


async def test_mock_login_is_404_when_disabled():
    """关闭时登录接口不存在（404），不泄露「有这个入口」。"""
    async with _client() as client:
        resp = await client.post(
            "/api/auth/mock/login",
            json={"username": "user01", "password": "666666"},
        )
    assert resp.status_code == 404
    assert "set-cookie" not in {k.lower() for k in resp.headers}


async def test_providers_list_mock_when_enabled(mock_sso_on):
    """打开时列表里多出一个 kind=mock 的合成供应商。"""
    async with _client() as client:
        resp = await client.get("/api/auth/providers")
    assert resp.status_code == 200
    mock_items = [item for item in resp.json() if item["kind"] == "mock"]
    assert len(mock_items) == 1
    assert mock_items[0]["code"] == MOCK_PROVIDER_CODE


async def test_mock_login_rejects_wrong_password(mock_sso_on):
    """口令不对 → 401，且不建立会话。"""
    async with _client() as client:
        resp = await client.post(
            "/api/auth/mock/login",
            json={"username": "user01", "password": "wrong"},
        )
        assert resp.status_code == 401
        assert session_cookie_name() not in client.cookies
        me = await client.get("/api/auth/me")
    assert me.status_code == 401


async def test_mock_login_creates_session_and_reuses_user(mock_sso_on):
    """固定账号登录 → 写会话 Cookie → /me 可用；再登一次复用同一本地用户。"""
    async with _client() as client:
        first = await client.post(
            "/api/auth/mock/login",
            json={"username": "user01", "password": "666666"},
        )
        assert first.status_code == 200
        assert first.json()["username"] == "user01"
        assert session_cookie_name() in client.cookies
        assert csrf_cookie_name() in client.cookies
        me = await client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json()["username"] == "user01"

    async with _client() as client:
        second = await client.post(
            "/api/auth/mock/login",
            json={"username": "user01", "password": "666666"},
        )
    assert second.status_code == 200
    async with SessionLocal() as db:
        count = await db.scalar(
            select(func.count()).select_from(AppUser).where(
                AppUser.username == "user01"
            )
        )
    assert count == 1


async def test_mock_login_rejects_cross_site_origin(mock_sso_on):
    """跨站来源的登录请求被挡下（login CSRF）：Origin 必须同源或在白名单里。"""
    async with _client() as client:
        resp = await client.post(
            "/api/auth/mock/login",
            json={"username": "user01", "password": "666666"},
            headers={"Origin": "http://evil.example"},
        )
    assert resp.status_code == 403


async def test_provision_mock_user_is_idempotent(mock_sso_on):
    """按固定账号找或建本地用户：重复调用返回同一行。"""
    async with SessionLocal() as db:
        first = await provision_mock_user(db)
        second = await provision_mock_user(db)
    assert first.id == second.id
    assert first.username == "user01"
    assert first.status == "active"