"""管理面 JSON API —— LLM 端点探测（V4.10）。

页面迁到 SvelteKit 后「获取模型列表 / 测试连接」一度只剩 ``llm_probe``
模块（只有测试在用）。补回 JSON API ``POST /admin/api/llm/probe`` 之后，
这里钉住四件事：两种模式的结果形状、失败分类稳定、限流时不误报成「配置
写错」、编辑态留空 Key 沿用库里已存密钥。
"""

from __future__ import annotations

import uuid

import pytest

from app.core.crypto import encrypt
from app.repo.llm_endpoint_repo import llm_endpoint_repo
from services.admin_web.llm_probe import LlmProbeError, ProbeResult
from services.admin_web.routes import api_llm_probe as probe_module


async def _logged_in_client():
    from tests.test_admin_web import _create_seeded_logged_in_super_admin

    client, _, _, csrf = await _create_seeded_logged_in_super_admin()
    return client, csrf


async def test_probe_models_mode_returns_model_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """models 模式：把地址+密钥交给 fetch_models，原样回候选列表。"""
    calls: dict[str, str] = {}

    async def fake_fetch(base_url: str, api_key: str) -> list[str]:
        calls["base_url"] = base_url
        calls["api_key"] = api_key
        return ["deepseek-chat", "deepseek-reasoner"]

    monkeypatch.setattr(probe_module, "fetch_models", fake_fetch)
    client, csrf = await _logged_in_client()
    try:
        response = await client.post(
            "/admin/api/llm/probe",
            headers={"x-csrf-token": csrf},
            json={
                "mode": "models",
                "baseUrl": "https://api.deepseek.com/v1",
                "apiKey": "sk-test",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True
        assert body["mode"] == "models"
        assert body["models"] == ["deepseek-chat", "deepseek-reasoner"]
        assert calls == {
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-test",
        }
    finally:
        await client.aclose()


async def test_probe_test_mode_checks_chat_endpoint_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test 模式：先探对话端点，模型列表只是锦上添花（LLM-05）。"""
    order: list[str] = []

    async def fake_probe(base_url: str, api_key: str, model: str) -> ProbeResult:
        order.append("probe_chat")
        return ProbeResult(latency_ms=42, model=model or "m1", reply="pong")

    async def fake_fetch(base_url: str, api_key: str) -> list[str]:
        order.append("fetch_models")
        return ["m1"]

    monkeypatch.setattr(probe_module, "probe_chat", fake_probe)
    monkeypatch.setattr(probe_module, "fetch_models", fake_fetch)
    client, csrf = await _logged_in_client()
    try:
        response = await client.post(
            "/admin/api/llm/probe",
            headers={"x-csrf-token": csrf},
            json={
                "mode": "test",
                "baseUrl": "https://llm.example/v1",
                "apiKey": "sk-test",
                "model": "m1",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True
        assert body["mode"] == "test"
        assert body["model"] == "m1"
        assert body["latencyMs"] == 42
        assert body["reply"] == "pong"
        assert body["models"] == ["m1"]
        assert order[0] == "probe_chat"
    finally:
        await client.aclose()


async def test_probe_failure_returns_stable_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """探测失败：400 + 稳定分类，不带上游正文（LLM-06 / UX-37）。"""

    async def fake_fetch(base_url: str, api_key: str) -> list[str]:
        raise LlmProbeError(
            "GET /models failed: HTTP 401. The API key was rejected.",
            status_code=401,
            code="http_401",
        )

    monkeypatch.setattr(probe_module, "fetch_models", fake_fetch)
    client, csrf = await _logged_in_client()
    try:
        response = await client.post(
            "/admin/api/llm/probe",
            headers={"x-csrf-token": csrf},
            json={"mode": "models", "baseUrl": "https://llm.example/v1", "apiKey": "sk-secret"},
        )
        assert response.status_code == 400, response.text
        body = response.json()
        assert body["ok"] is False
        assert body["errorCode"] == "http_401"
        assert body["models"] == []
        assert "sk-secret" not in response.text
    finally:
        await client.aclose()


async def test_probe_rate_limited_test_mode_is_marked_limited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """402/429：对话被额度拦住，但地址与密钥已用模型列表验证可用。"""

    async def fake_probe(base_url: str, api_key: str, model: str) -> ProbeResult:
        raise LlmProbeError(
            "POST /chat/completions failed: HTTP 429.",
            status_code=429,
            code="http_429",
        )

    async def fake_fetch(base_url: str, api_key: str) -> list[str]:
        return ["m1"]

    monkeypatch.setattr(probe_module, "probe_chat", fake_probe)
    monkeypatch.setattr(probe_module, "fetch_models", fake_fetch)
    client, csrf = await _logged_in_client()
    try:
        response = await client.post(
            "/admin/api/llm/probe",
            headers={"x-csrf-token": csrf},
            json={"mode": "test", "baseUrl": "https://llm.example/v1", "model": "m1"},
        )
        assert response.status_code == 400, response.text
        body = response.json()
        assert body["ok"] is False
        assert body["errorCode"] == "http_429"
        assert body["limited"] is True
        assert body["models"] == ["m1"]
    finally:
        await client.aclose()


async def test_probe_with_code_reuses_stored_key(
    db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """编辑态留空 Key：沿用库里已存密钥与地址。"""
    code = f"probe-{uuid.uuid4().hex[:8]}"
    await llm_endpoint_repo.create(
        db,
        code=code,
        name="Probe Endpoint",
        base_url="https://stored.example/v1",
        model="stored-model",
        api_key_cipher=encrypt("sk-stored"),
        priority=10,
        enabled=1,
    )
    await db.commit()
    captured: dict[str, str] = {}

    async def fake_fetch(base_url: str, api_key: str) -> list[str]:
        captured["base_url"] = base_url
        captured["api_key"] = api_key
        return []

    monkeypatch.setattr(probe_module, "fetch_models", fake_fetch)
    client, csrf = await _logged_in_client()
    try:
        response = await client.post(
            "/admin/api/llm/probe",
            headers={"x-csrf-token": csrf},
            json={"mode": "models", "code": code, "apiKey": ""},
        )
        assert response.status_code == 200, response.text
        assert captured == {
            "base_url": "https://stored.example/v1",
            "api_key": "sk-stored",
        }
        # 缺 baseUrl 时是 400，不是 500。
        missing = await client.post(
            "/admin/api/llm/probe",
            headers={"x-csrf-token": csrf},
            json={"mode": "models"},
        )
        assert missing.status_code == 400, missing.text
    finally:
        await client.aclose()
