"""client-ui 的 SSG 静态站点由客户端服务同源托管（V4.38）。

client-ui 不再是独立 Node 网关：``npm run build`` 产出的 ``build/`` 是一份
纯静态站点（预渲染 HTML 壳 + 带哈希的 ``_app/`` 资源 + ``200.html`` 回退页），
由 ``app/api/routes/client_ui.py`` 挂在站点根路径下。这里把「Python 只做文件
分发」的契约钉住：

- ``/`` 回预渲染的 ``index.html`` 原文，Python 不往里填任何数据；
- 没预渲染的无扩展名路径回 ``200.html``（交给浏览器里的 SvelteKit 路由）；
- 带扩展名的资源找不到就 404，**绝不**回退成 HTML 壳；
- ``/api/**``、``/auth/**``、``/docs/**`` 等后端前缀没命中路由时是 JSON 404，
  不被 SPA 回退页吃掉；FastAPI 自带的 ``/docs``、``/openapi.json`` 仍可用；
- 目录穿越被拒、尾斜杠被规范化、缓存头与安全响应头符合预期。

用 ``tmp_path`` 造一份最小构建产物（``client_ui_dist_dir`` 指向它），
不依赖本机是否跑过 ``npm run build``。
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.config.settings import settings

INDEX_HTML = "<!doctype html><title>client-index-shell</title>"
FALLBACK_HTML = "<!doctype html><title>client-spa-fallback</title>"
APP_JS = "console.log('client-app');"
FAVICON = "<svg xmlns='http://www.w3.org/2000/svg'/>"


@pytest.fixture()
def dist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """一份最小构建产物，并把 ``client_ui_dist_dir`` 指过去。"""
    root = tmp_path / "dist"
    (root / "_app" / "immutable" / "entry").mkdir(parents=True)
    (root / "index.html").write_text(INDEX_HTML, encoding="utf-8")
    (root / "200.html").write_text(FALLBACK_HTML, encoding="utf-8")
    (root / "_app" / "immutable" / "entry" / "app.abc123.js").write_text(APP_JS, encoding="utf-8")
    (root / "favicon.svg").write_text(FAVICON, encoding="utf-8")
    monkeypatch.setattr(settings, "client_ui_dist_dir", str(root))
    return root


def _client() -> httpx.AsyncClient:
    """不带会话的 ASGI 客户端：静态分发与登录态无关。"""
    from app.main import create_app

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()),
        base_url="http://test",
        follow_redirects=False,
    )


async def test_root_serves_the_prerendered_shell_verbatim(dist: Path) -> None:
    """``/`` → ``index.html`` 原文直出，Python 不渲染页面。"""
    client = _client()
    try:
        response = await client.get("/")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        assert response.text == INDEX_HTML
        assert response.headers["cache-control"] == "no-cache"
    finally:
        await client.aclose()


async def test_unmatched_pages_fall_back_to_the_spa_shell(dist: Path) -> None:
    """没预渲染的无扩展名路径回 ``200.html``（SvelteKit 在浏览器里路由）。"""
    client = _client()
    try:
        for path in ("/no-such-page", "/conversations/conv-123", "/a/b/c"):
            response = await client.get(path)
            assert response.status_code == 200, (path, response.status_code)
            assert response.text == FALLBACK_HTML, path
            assert response.headers["cache-control"] == "no-cache"
    finally:
        await client.aclose()


async def test_missing_assets_are_404_and_never_fall_back_to_html(dist: Path) -> None:
    """带扩展名的资源找不到就是 404——回退成 HTML 壳会让浏览器把 HTML 当 JS 解析。"""
    client = _client()
    try:
        for path in (
            "/_app/immutable/entry/missing.js",
            "/_app/immutable/assets/missing.css",
            "/nope.js",
            "/missing.css",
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
        hashed = await client.get("/_app/immutable/entry/app.abc123.js")
        assert hashed.status_code == 200
        assert hashed.text == APP_JS
        assert hashed.headers["content-type"].startswith("text/javascript")
        assert hashed.headers["cache-control"] == "public, max-age=31536000, immutable"

        favicon = await client.get("/favicon.svg")
        assert favicon.status_code == 200
        assert favicon.text == FAVICON
        assert favicon.headers["cache-control"] == "no-cache"

        page = await client.get("/")
        assert page.headers["cache-control"] == "no-cache"
    finally:
        await client.aclose()


async def test_backend_prefixes_are_never_swallowed_by_the_spa_fallback(dist: Path) -> None:
    """后端前缀没命中具体路由时回 JSON 404，不落到 SPA 回退页。"""
    client = _client()
    try:
        for path in (
            "/api/definitely-not-here",
            "/api",
            "/auth/whatever",
            "/docs/whatever",
            "/redoc/whatever",
            "/openapi.json/whatever",
        ):
            response = await client.get(path)
            assert response.status_code == 404, (path, response.status_code)
            assert response.headers["content-type"].startswith("application/json")
            assert response.json() == {"detail": "Not Found"}
    finally:
        await client.aclose()


async def test_fastapi_docs_endpoints_are_not_shadowed(dist: Path) -> None:
    """FastAPI 自带的 ``/docs`` 与 ``/openapi.json`` 仍然可用（兜底路由最后注册）。"""
    client = _client()
    try:
        docs = await client.get("/docs")
        assert docs.status_code == 200
        assert docs.headers["content-type"].startswith("text/html")

        schema = await client.get("/openapi.json")
        assert schema.status_code == 200
        assert "/api/health" in schema.json()["paths"]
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
            "/%2e%2e/secret.txt",
            "/..%2fsecret.txt",
            "/%2e%2e%2fsecret.txt",
            "/some/../../secret.txt",
        ):
            response = await client.get(path)
            assert response.status_code == 404, (path, response.status_code)
            assert "secret" not in response.text
        if link is not None:
            escaped = await client.get("/_app/escaped.txt")
            assert escaped.status_code == 404
            assert "outside-secret" not in escaped.text
    finally:
        await client.aclose()


async def test_trailing_slash_is_canonicalized(dist: Path) -> None:
    """除根路径外，带尾斜杠的地址 308 去掉尾斜杠并保留 query。"""
    client = _client()
    try:
        slash = await client.get("/some/page/")
        assert slash.status_code == 308
        assert slash.headers["location"] == "/some/page"

        query = await client.get("/some/page/?q=abc&page=2")
        assert query.status_code == 308
        assert query.headers["location"] == "/some/page?q=abc&page=2"

        # 根路径本身不重定向，直接回 index.html。
        index = await client.get("/")
        assert index.status_code == 200
        assert index.text == INDEX_HTML
    finally:
        await client.aclose()


async def test_missing_build_directory_is_a_clean_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没构建过前端（目录不存在）时：页面 404，后端端点照常工作。"""
    monkeypatch.setattr(settings, "client_ui_dist_dir", str(tmp_path / "nope"))
    client = _client()
    try:
        root = await client.get("/")
        assert root.status_code == 404
        assert root.headers["content-type"].startswith("application/json")

        page = await client.get("/some/page")
        assert page.status_code == 404
        assert page.headers["content-type"].startswith("application/json")

        providers = await client.get("/api/auth/providers")
        assert providers.status_code == 200
    finally:
        await client.aclose()


async def test_html_csp_does_not_shadow_the_page_meta_policy(dist: Path) -> None:
    """静态 HTML 只补 ``frame-ancestors``（页面自带 SvelteKit 的 hash CSP meta）。"""
    client = _client()
    try:
        page = await client.get("/")
        assert page.status_code == 200
        assert page.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert page.headers["x-frame-options"] == "DENY"
        assert page.headers["x-content-type-options"] == "nosniff"

        api = await client.get("/api/auth/providers")
        assert api.status_code == 200
        policy = api.headers["content-security-policy"]
        assert "default-src 'self'" in policy
        assert "frame-ancestors 'none'" in policy
    finally:
        await client.aclose()
