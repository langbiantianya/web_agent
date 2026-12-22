"""admin-ui 的 SSG 静态站点由 admin-web 同源托管。

admin-ui 不再是独立 Node 服务：``npm run build`` 产出的 ``build/`` 是一份
纯静态站点（预渲染 HTML 壳 + 带哈希的 ``_app/`` 资源 + ``200.html`` 回退页），
由 ``services/admin_web/routes/admin_ui.py`` 挂在 ``/admin`` 下。这里把
「Python 只做文件分发」的契约钉住：

- 预渲染页面按 URL → ``<route>.html`` 原文直出，Python 不往里填任何数据；
- 没预渲染的无扩展名路径回 ``200.html``（动态路由 ``/admin/workflows/{code}``）；
- 带扩展名的资源找不到就 404，**绝不**回退成 HTML 壳；
- ``/admin/api/**`` 等后端前缀没命中路由时是 JSON 404，不被 SPA 回退页吃掉；
- 目录穿越被拒、尾斜杠被规范化、缓存头与 CSP 不与页面自带 meta 冲突。

用 ``tmp_path`` 造一份最小构建产物（``admin_ui_dist_dir`` 指向它），
不依赖本机是否跑过 ``npm run build``。
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.config.settings import settings

INDEX_HTML = "<!doctype html><title>index-shell</title>"
LOGIN_HTML = "<!doctype html><title>login-shell</title>"
AGENTS_HTML = "<!doctype html><title>agents-shell</title>"
COMPONENTS_HTML = "<!doctype html><title>components-shell</title>"
FALLBACK_HTML = "<!doctype html><title>spa-fallback</title>"
APP_JS = "console.log('app');"
EDITOR_JS = "// workflow editor"


@pytest.fixture()
def dist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """一份最小构建产物，并把 ``admin_ui_dist_dir`` 指过去。"""
    root = tmp_path / "dist"
    (root / "_app" / "immutable" / "entry").mkdir(parents=True)
    (root / "access").mkdir()
    (root / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    (root / "login.html").write_text(LOGIN_HTML, encoding="utf-8")
    (root / "agents.html").write_text(AGENTS_HTML, encoding="utf-8")
    (root / "access" / "components.html").write_text(COMPONENTS_HTML, encoding="utf-8")
    (root / "200.html").write_text(FALLBACK_HTML, encoding="utf-8")
    (root / "_app" / "immutable" / "entry" / "app.abc123.js").write_text(APP_JS, encoding="utf-8")
    (root / "workflow-editor.js").write_text(EDITOR_JS, encoding="utf-8")
    (root / "robots.txt").write_text("User-agent: *\n", encoding="utf-8")
    monkeypatch.setattr(settings, "admin_ui_dist_dir", str(root))
    return root


def _client() -> httpx.AsyncClient:
    """不带会话的 ASGI 客户端：静态分发与登录态无关。"""
    from services.admin_web.app import app as admin_app

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_app),
        base_url="http://test",
        follow_redirects=False,
    )


async def test_prerendered_pages_are_served_verbatim(dist: Path) -> None:
    """预渲染页面直出构建产物原文：``/admin/agents`` → ``agents.html``。"""
    client = _client()
    try:
        for path, expected in (
            ("/admin/", INDEX_HTML),
            ("/admin/login", LOGIN_HTML),
            ("/admin/agents", AGENTS_HTML),
            ("/admin/access/components", COMPONENTS_HTML),
        ):
            response = await client.get(path)
            assert response.status_code == 200, (path, response.status_code)
            assert response.headers["content-type"].startswith("text/html")
            assert response.text == expected, path
    finally:
        await client.aclose()


async def test_unmatched_pages_fall_back_to_the_spa_shell(dist: Path) -> None:
    """没预渲染的无扩展名路径回 ``200.html``（SvelteKit 在浏览器里路由）。"""
    client = _client()
    try:
        for path in ("/admin/workflows/wf-123", "/admin/workflows/wf-1/canvas", "/admin/no-such-page"):
            response = await client.get(path)
            assert response.status_code == 200, (path, response.status_code)
            assert response.text == FALLBACK_HTML, path
    finally:
        await client.aclose()


async def test_missing_assets_are_404_and_never_fall_back_to_html(dist: Path) -> None:
    """带扩展名的资源找不到就是 404——回退成 HTML 壳会让浏览器把 HTML 当 JS 解析。"""
    client = _client()
    try:
        for path in (
            "/admin/_app/immutable/entry/missing.js",
            "/admin/static/workflow-editor.js",
            "/admin/static/admin.css",
            "/admin/nope.js",
        ):
            response = await client.get(path)
            assert response.status_code == 404, (path, response.status_code)
            assert response.text != FALLBACK_HTML
            assert response.headers["content-type"].startswith("application/json")
    finally:
        await client.aclose()


async def test_assets_are_served_with_expected_cache_headers(dist: Path) -> None:
    """带哈希的 ``_app/immutable/**`` 长缓存；HTML 与不带哈希的资源每次校验。"""
    client = _client()
    try:
        hashed = await client.get("/admin/_app/immutable/entry/app.abc123.js")
        assert hashed.status_code == 200
        assert hashed.text == APP_JS
        assert hashed.headers["content-type"].startswith("text/javascript")
        assert hashed.headers["cache-control"] == "public, max-age=31536000, immutable"

        editor = await client.get("/admin/workflow-editor.js")
        assert editor.status_code == 200
        assert editor.text == EDITOR_JS
        assert editor.headers["cache-control"] == "no-cache"

        robots = await client.get("/admin/robots.txt")
        assert robots.status_code == 200
        assert robots.headers["cache-control"] == "no-cache"

        page = await client.get("/admin/agents")
        assert page.headers["cache-control"] == "no-cache"
    finally:
        await client.aclose()


async def test_backend_prefixes_are_never_swallowed_by_the_spa_fallback(dist: Path) -> None:
    """后端前缀没命中具体路由时回 JSON 404，不落到 SPA 回退页。"""
    client = _client()
    try:
        for path in (
            "/admin/api/definitely-not-here",
            "/admin/api",
            "/admin/auth/whatever",
            "/admin/logout",
            "/admin/login/super-admin",
            "/admin/login/oauth/github",
        ):
            response = await client.get(path)
            assert response.status_code == 404, (path, response.status_code)
            assert response.headers["content-type"].startswith("application/json")
            assert response.json() == {"detail": "Not Found"}
    finally:
        await client.aclose()


async def test_path_traversal_is_rejected(dist: Path, tmp_path: Path) -> None:
    """``..``、编码后的 ``..`` 与外部符号链接都不许读出站点目录之外的文件。"""
    secret = tmp_path / "secret.txt"
    secret.write_text("top-secret", encoding="utf-8")

    outside = tmp_path / "outside.txt"
    outside.write_text("outside-secret", encoding="utf-8")
    link = dist / "_app" / "escaped.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):  # pragma: no cover - Windows 无权限建符号链接
        link = None  # type: ignore[assignment]

    client = _client()
    try:
        for path in (
            "/admin/%2e%2e/secret.txt",
            "/admin/..%2fsecret.txt",
            "/admin/%2e%2e%2fsecret.txt",
            "/admin/agents/../../secret.txt",
        ):
            response = await client.get(path)
            assert response.status_code == 404, (path, response.status_code)
            assert "secret" not in response.text
        if link is not None:
            escaped = await client.get("/admin/_app/escaped.txt")
            assert escaped.status_code == 404
            assert "outside-secret" not in escaped.text
    finally:
        await client.aclose()


async def test_trailing_slash_is_canonicalized(dist: Path) -> None:
    """``/admin`` → ``/admin/``；其余带尾斜杠的页面地址 308 去掉尾斜杠。"""
    client = _client()
    try:
        root = await client.get("/admin")
        assert root.status_code == 308
        assert root.headers["location"] == "/admin/"

        slash = await client.get("/admin/login/")
        assert slash.status_code == 308
        assert slash.headers["location"] == "/admin/login"

        query = await client.get("/admin/agents/?q=abc&page=2")
        assert query.status_code == 308
        assert query.headers["location"] == "/admin/agents?q=abc&page=2"

        # 根路径本身不再重定向，直接回 index.html。
        index = await client.get("/admin/")
        assert index.status_code == 200
        assert index.text == INDEX_HTML
    finally:
        await client.aclose()


async def test_missing_build_directory_is_a_clean_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没构建过前端（目录不存在）时：页面 404，后端端点照常工作。"""
    monkeypatch.setattr(settings, "admin_ui_dist_dir", str(tmp_path / "nope"))
    client = _client()
    try:
        page = await client.get("/admin/agents")
        assert page.status_code == 404
        assert page.headers["content-type"].startswith("application/json")

        health = await client.get("/admin/health")
        assert health.status_code == 200
        assert health.json()["service"] == "admin-web"

        session = await client.get("/admin/api/session")
        assert session.status_code == 401
    finally:
        await client.aclose()


async def test_html_csp_does_not_shadow_the_page_meta_policy(dist: Path) -> None:
    """静态 HTML 只补 ``frame-ancestors``（页面自带 SvelteKit 的 hash CSP meta）。"""
    client = _client()
    try:
        page = await client.get("/admin/agents")
        assert page.status_code == 200
        assert page.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert page.headers["x-frame-options"] == "DENY"

        api = await client.get("/admin/api/session")
        assert api.status_code == 401
        policy = api.headers["content-security-policy"]
        assert "default-src 'self'" in policy
        assert "frame-ancestors 'none'" in policy
    finally:
        await client.aclose()