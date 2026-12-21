"""Admin 全模块验收矩阵。

这里不复述单个表单的字段测试，而是覆盖跨页面、跨模块、容易被局部用例漏掉
的契约：**Python 侧不再提供页面**（所有页面由 SvelteKit 渲染）、**所有
``/admin/api/*`` 写入口统一 fail-closed**，以及画布校验的诊断遵循所选语言。
"""

from __future__ import annotations

import re
import uuid

import httpx
import pytest

from app.repo.agent_repo import agent_repo
from app.repo.workflow_repo import workflow_repo
from services.admin_web.registry import PAGE_SPECS
from services.admin_web.app import app as admin_app


async def _logged_in_client() -> tuple[httpx.AsyncClient, str]:
    """复用既有真实 Session 登录器，返回 ASGI 浏览器客户端与 CSRF。"""
    from tests.test_admin_web import _create_seeded_logged_in_super_admin

    client, _, _, csrf = await _create_seeded_logged_in_super_admin()
    return client, csrf


@pytest.mark.asyncio
async def test_workflow_validation_has_english_diagnostics():
    """The canvas validation API follows the selected admin locale."""
    client, csrf = await _logged_in_client()
    response = await client.post(
        "/admin/api/workflows/validate",
        headers={"x-csrf-token": csrf},
        json={
            "locale": "en",
            "definition": {
                "entry": "a",
                "nodes": [
                    {"id": "a", "type": "agent", "agentCode": "a"},
                    {"id": "b", "type": "agent", "agentCode": "b"},
                ],
                "edges": [
                    {"from": "a", "to": "b"},
                    {"from": "b", "to": "a"},
                ],
            },
        },
    )
    assert response.status_code == 200, response.text
    errors = response.json()["errors"]
    assert any("cycle" in item["message"] for item in errors)
    assert all(
        not re.search(r"[\u4e00-\u9fff]", item["message"])
        for item in errors
    )
    await client.aclose()


@pytest.mark.asyncio
async def test_every_admin_page_route_is_not_served_by_python():
    """注册表里的每个业务页面都不再由 Python 提供（一律 404）。

    页面由 SvelteKit 渲染；Python 侧如果哪天空心化失败、又把页面挂回来，
    这条会立刻变红。同时确认响应里不会回显敏感列。
    """
    client, _ = await _logged_in_client()
    try:
        for spec in PAGE_SPECS:
            response = await client.get(spec.route)
            assert response.status_code == 404, (spec.code, spec.route, response.status_code)
            assert "api_key_cipher" not in response.text
            assert "password_hash" not in response.text
            assert "$argon2" not in response.text
    finally:
        await client.aclose()


def _mutating_api_paths() -> list[tuple[str, str]]:
    """枚举 ``/admin/api/*`` 下的全部写入口（method, path）。

    直接从应用的路由表取，新增接口自动纳入，不用手工维护名单。
    """
    entries: list[tuple[str, str]] = []
    for route in admin_app.routes:
        path = getattr(route, "path", None) or ""
        if not path.startswith("/admin/api/"):
            continue
        methods = sorted(getattr(route, "methods", None) or [])
        for method in methods:
            if method in {"POST", "PUT", "PATCH", "DELETE"}:
                entries.append((method, path))
    return entries


@pytest.mark.asyncio
async def test_all_mutating_admin_api_routes_reject_missing_csrf():
    """所有 ``/admin/api/*`` 写入口：缺 CSRF 头一律 403 ``invalid_csrf``。

    用路由表枚举，避免新增接口漏调统一鉴权助手。
    """
    client, _ = await _logged_in_client()
    entries = _mutating_api_paths()
    assert entries, "路由表里没找到任何 /admin/api/* 写入口"
    try:
        for method, path in entries:
            # 路径参数填一个不存在的值：权限判定是平台超管直接放行，
            # CSRF 校验先于资源存在性，所以拿到的必须是 invalid_csrf。
            concrete = re.sub(r"\{[^}]+\}", "missing", path)
            response = await client.request(method, concrete, json={})
            assert response.status_code == 403, (method, path, response.status_code, response.text)
            assert response.json().get("code") == "invalid_csrf", (method, path, response.text)
    finally:
        await client.aclose()
