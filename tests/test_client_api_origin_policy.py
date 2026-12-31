"""客户端服务 —— 同源校验策略端点。

V4.38 起 client-ui 是 SSG 静态站点、由客户端服务同源托管，浏览器直接带浏览器
Origin 调 ``/api/*``，中间不再有网关。这个端点保留为**排查用途**：回显客户端
服务当前生效的同源校验模式（``app/api/deps.py`` 的 ``validate_origin``）：

- 配了 ``AUTH_ALLOWED_ORIGINS``：白名单比对（``mode=allowlist``）；
- 没配：按请求自身 ``scheme://Host`` 比对（``mode=host``）。

V4.10–V4.37 的 client-ui 网关会读它来决定转发哪个 Origin；网关已随 V4.38 删除。
"""

from __future__ import annotations

import httpx
import pytest

from app.config.settings import settings
from app.main import create_app


async def test_origin_policy_defaults_to_host_mode() -> None:
    """没配白名单时是 Host 模式，白名单为空。"""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/auth/origin-policy")
    assert response.status_code == 200, response.text
    assert response.json() == {"mode": "host", "origins": []}


async def test_origin_policy_reports_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    """配了白名单时回 allowlist，并去掉各项结尾斜杠。"""
    monkeypatch.setattr(
        settings,
        "auth_allowed_origins",
        ["https://app.example.com/", "https://ops.example.com"],
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/auth/origin-policy")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["mode"] == "allowlist"
    assert payload["origins"] == ["https://app.example.com", "https://ops.example.com"]
