"""client-ui（SvelteKit SSG）的静态站点托管。

client-ui 不再是独立 Node 网关：``npm run build`` 产出的 ``build/`` 是一份
**纯静态站点**——预渲染的 HTML 壳（``index.html``）、带哈希的 ``_app/`` 资源
与 ``200.html`` 回退页。这里只做**文件分发**，把它们同源挂在站点根路径
（``/``）下：

- ``/`` → ``index.html``；
- 找不到的无扩展名路径 → ``200.html``，交给浏览器里的 SvelteKit 路由决定；
- 带扩展名的路径（``_app/**``）找不到就是 404，**绝不**回退成 HTML 壳——
  否则浏览器拿一份 ``text/html`` 当 JS 解析；
- ``/api/**``、``/auth/**``、``/docs``、``/redoc``、``/openapi.json`` 等后端
  前缀没命中具体路由时回 JSON 404，不会被 SPA 回退页吃掉。

**Python 不渲染页面**：返回的是构建产物里的静态文件，不往里面填任何数据；
登录、数据加载与 SSE 全部由浏览器里的 SvelteKit 调同源 ``/api/*`` 完成。

本模块必须**最后**注册（见 ``app/main.py`` 的 ``create_app``）：它的
``{path:path}`` 通配路由兜住所有没命中具体端点的 GET 请求，注册早了会把
后面的路由（以及 FastAPI 自带的文档端点）全部吃掉。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import Request
from starlette.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

from app.config.settings import settings

#: 目录索引与没有匹配路由时的 SPA 回退页（adapter-static 的 fallback）。
_INDEX = "index.html"
_FALLBACK = "200.html"
#: 带内容哈希的构建产物：文件名变了 URL 就变，可以放心长缓存。
_IMMUTABLE_PREFIX = "_app/immutable/"
_CACHE_IMMUTABLE = "public, max-age=31536000, immutable"
#: HTML 壳与不带哈希的资源每次都要回源校验（壳里引用的是哈希文件名）。
_CACHE_REVALIDATE = "no-cache"
#: 只属于后端的前缀（JSON API、认证动作、接口文档）。没命中具体路由时回
#: JSON 404，不能落到 SPA 回退页——否则 GET 一个 POST-only 端点会拿到一张
#: HTML 壳，或者未知的 ``/api/xxx`` 被误当成前端路由。
_BACKEND_ONLY_PREFIXES = (
    "api",
    "auth",
    "docs",
    "redoc",
    "openapi.json",
)


def _not_found() -> Response:
    """与挂在 ``/`` 的 FastAPI 相同的 404 形状，调用方拿到的始终是 JSON。"""
    return JSONResponse({"detail": "Not Found"}, status_code=404)


def _dist_root() -> Path | None:
    """静态站点目录；配置留空时落在仓库的 ``services/client_ui/build``。

    目录不存在（没跑过前端构建的环境）时返回 None，路由一律 404——
    只跑后端单测、或只提供 API 的部署不该因为缺前端产物起不来。
    """
    configured = (settings.client_ui_dist_dir or "").strip()
    if configured:
        root = Path(configured).expanduser()
        if not root.is_absolute():
            root = Path.cwd() / root
    else:
        repo_root = Path(__file__).resolve().parents[3]
        root = repo_root / "services" / "client_ui" / "build"
    try:
        resolved = root.resolve(strict=True)
    except OSError:
        return None
    return resolved if resolved.is_dir() else None


def _resolve_within(root: Path, relative: str) -> Path | None:
    """把 URL 相对路径拼进站点目录；越界（``..``、空字节、符号链接外逃）返回 None。"""
    text = relative.replace("\\", "/")
    if "\x00" in text:
        return None
    parts = [part for part in text.split("/") if part not in {"", "."}]
    if any(part == ".." for part in parts):
        return None
    candidate = root.joinpath(*parts) if parts else root
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if resolved != root and not resolved.is_relative_to(root):
        return None
    return resolved


def _pick_page(root: Path, relative: str) -> Path | None:
    """无扩展名路径 → 预渲染页面：``""`` → ``index.html``、``foo`` → ``foo.html``。"""
    if relative == "":
        index = root / _INDEX
        return index if index.is_file() else None
    base = _resolve_within(root, relative)
    if base is None:
        return None
    for candidate in (base, base.with_name(base.name + ".html"), base / _INDEX):
        if candidate.is_file():
            return candidate
    return None


def _file_response(root: Path, path: Path) -> Response:
    """回一个静态文件，按产物类型选缓存策略。"""
    relative = path.relative_to(root).as_posix()
    cache = (
        _CACHE_IMMUTABLE if relative.startswith(_IMMUTABLE_PREFIX) else _CACHE_REVALIDATE
    )
    return FileResponse(path, headers={"Cache-Control": cache})


def _serve(root: Path, relative: str) -> Response:
    """按 URL 相对路径回文件：资源 → 预渲染页 → SPA 回退页。"""
    last_segment = relative.rsplit("/", 1)[-1]
    if "." in last_segment:
        # 资源请求（_app/**、favicon.svg…）：找不到就是 404。
        target = _resolve_within(root, relative)
        if target is None or not target.is_file():
            return _not_found()
        return _file_response(root, target)

    page = _pick_page(root, relative)
    if page is not None:
        return _file_response(root, page)

    fallback = root / _FALLBACK
    if fallback.is_file():
        return _file_response(root, fallback)
    return _not_found()


def _is_backend_only(relative: str) -> bool:
    """后端独占前缀（API / 认证动作 / 接口文档）：任何情况下都不回 SPA 回退页。"""
    for prefix in _BACKEND_ONLY_PREFIXES:
        if relative == prefix or relative.startswith(prefix + "/"):
            return True
    return False


def register(app: Any) -> None:
    """把 client-ui 的静态站点挂到站点根路径。"""

    @app.get("/")
    async def client_ui_root() -> Response:
        """``/`` → 预渲染的 ``index.html``（缺构建产物时回 JSON 404）。"""
        root = _dist_root()
        if root is None:
            return _not_found()
        return _serve(root, "")

    @app.get("/{path:path}")
    async def client_ui_static(path: str, request: Request) -> Response:
        """分发 client-ui 的静态文件：预渲染页面、``_app`` 资源与 SPA 回退页。"""
        relative = path.strip("/")
        if path.endswith("/") and relative:
            # 带尾斜杠的地址 308 去掉——预渲染页以根路径引用 _app 资源，
            # 多出来的尾斜杠没有意义，也让回退页的 URL 保持唯一形态。
            query = request.url.query
            target = f"/{relative}" + (f"?{query}" if query else "")
            return RedirectResponse(target, status_code=308)
        if _is_backend_only(relative):
            return _not_found()
        root = _dist_root()
        if root is None:
            return _not_found()
        return _serve(root, relative)
