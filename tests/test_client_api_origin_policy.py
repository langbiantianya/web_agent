"""客户端服务 —— 同源校验策略端点（给 client-ui 网关）。

client-ui 转发 ``/api/*``、``/auth/*`` 时会带浏览器发来的 ``Origin``。客户端
服务有两种同源校验模式（``app/api/deps.py`` 的 ``validate_origin``）：

- 配了 ``AUTH_ALLOWED_ORIGINS``：白名单比对，网关必须**原样转发**浏览器 Origin；
- 没配：按请求自身 ``scheme://Host`` 比对，网关要把 Origin **改写**成客户端
  服务自己的地址。

方向搞反就会把所有写请求全部拒掉。所以网关不能自己读一份环境变量去猜，
而是问这个端点要「当前真实生效的是哪种模式」。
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
