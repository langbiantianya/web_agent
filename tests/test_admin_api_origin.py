"""管理面 JSON API —— 同源校验策略（V4.10 / V4.12）。

``/admin/api/origin-policy`` 报告当前是**白名单模式**还是 **Host 模式**：
写请求的 Origin 校验在 Python 侧按这份策略执行。V4.10 时它是给 admin-ui
网关读的（据此决定转发哪个 Origin）；V4.12 起 admin-ui 是 SSG、浏览器
同源直连，网关没了，这个端点保留为部署排查与脚本核对的只读窗口。
"""

from __future__ import annotations

import httpx

from services.admin_web.app import app as admin_asgi_app


async def test_origin_policy_reports_mode_and_origins() -> None:
    """策略端点不需要登录，返回模式与白名单。"""
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    ) as client:
        response = await client.get("/admin/api/origin-policy")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["mode"] in {"allowlist", "host"}
        # 两种模式是互斥的：Host 模式没有白名单。
        if payload["mode"] == "host":
            assert payload["origins"] == []
        for origin in payload["origins"]:
            assert origin == origin.rstrip("/")
