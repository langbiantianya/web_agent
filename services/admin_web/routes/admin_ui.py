"""admin-ui（SvelteKit SSG）的静态站点托管。

admin-ui 不再是独立 Node 服务：``npm run build`` 产出的 ``build/`` 是一份
纯静态站点——预渲染的 HTML 壳（``index.html``、``agents.html``…）、带哈希的
``_app/`` 资源与 ``200.html`` 回退页。这里只做**文件分发**，把它们同源挂在
``/admin`` 下：

- ``/admin/`` → ``index.html``；``/admin/agents`` → ``agents.html``；
- 找不到的无扩展名路径 → ``200.html``，交给浏览器里的 SvelteKit 路由决定
  渲染哪一页（``/admin/workflows/{code}`` 这类动态路由就走它）；
- 带扩展名的路径（``_app/**``、``workflow-editor.js``）找不到就是 404，
  **绝不**回退成 HTML 壳——否则浏览器拿一份 ``text/html`` 当 JS 解析；
- ``/admin/api/**``、``/admin/auth/**`` 等后端前缀没命中具体路由时回 JSON
  404，不会被 SPA 回退页吃掉。

**Python 不渲染页面**：返回的是构建产物里的静态文件，不往里面填任何数据；
页面数据全部由浏览器里的 SvelteKit 调 ``/admin/api/*`` 拉取。

本模块必须**最后**注册（见 ``routes/__init__.py``）：它的 ``{path:path}``
通配路由兜住所有没命中具体端点的 ``/admin/**``，注册早了会把后面的路由
（以及 ``app.py`` 末尾挂的遗留 API）全部吃掉。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ludic.web import Request
from starlette.responses import (
    FileResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

from app.config.settings import settings

#: 静态站点挂载的公开前缀，与 SvelteKit 的 ``paths.base`` 对齐。
ADMIN_PREFIX = "/admin"
#: 目录索引与没有匹配路由时的 SPA 回退页（adapter-static 的 fallback）。
_INDEX = "index.html"
_FALLBACK = "200.html"
#: 带内容哈希的构建产物：文件名变了 URL 就变，可以放心长缓存。
_IMMUTABLE_PREFIX = "_app/immutable/"
_CACHE_IMMUTABLE = "public, max-age=31536000, immutable"
#: HTML 壳与不带哈希的资源每次都要回源校验（壳里引用的是哈希文件名）。
_CACHE_REVALIDATE = "no-cache"
#: 只属于后端的前缀（JSON API、认证动作）。没命中具体路由时回 JSON 404，
#: 不能落到 SPA 回退页——否则 GET 一个 POST-only 端点会拿到一张 HTML 壳。
_BACKEND_ONLY_PREFIXES = (
    "api",
    "auth",
    "logout",
    "login/super-admin",
    "login/oauth",
    "super-admin",
)


def _not_found() -> Response:
    """与挂在 ``/`` 的 FastAPI 相同的 404 形状，调用方拿到的始终是 JSON。"""
    return JSONResponse({"detail": "Not Found"}, status_code=404)


def _dist_root() -> Path | None:
    """静态站点目录；配置留空时落在仓库的 ``services/admin_ui/build``。

    目录不存在（没跑过前端构建的环境）时返回 None，路由一律 404——
    只跑后端单测、或只提供 API 的部署不该因为缺前端产物起不来。
    """
    configured = (settings.admin_ui_dist_dir or "").strip()
    if configured:
        root = Path(configured).expanduser()
        if not root.is_absolute():
            root = Path.cwd() / root
    else:
        repo_root = Path(__file__).resolve().parents[3]
        root = repo_root / "services" / "admin_ui" / "build"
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
    """无扩展名路径 → 预渲染页面：``""`` → ``index.html``、``agents`` → ``agents.html``。"""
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
        # 资源请求（_app/**、workflow-editor.js、robots.txt…）：找不到就是 404。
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
    """后端独占前缀（API / 认证动作）：任何情况下都不回 SPA 回退页。"""
    for prefix in _BACKEND_ONLY_PREFIXES:
        if relative == prefix or relative.startswith(prefix + "/"):
            return True
    return False


def register(app: Any) -> None:
    """把 admin-ui 的静态站点挂到 ``/admin`` 下。"""

    @app.get("/admin")
    async def admin_ui_root() -> Response:
        """``/admin`` → ``/admin/``：预渲染页用相对路径引用资源，缺尾斜杠会解析错。"""
        return RedirectResponse(f"{ADMIN_PREFIX}/", status_code=308)

    @app.get("/admin/{path:path}")
    async def admin_ui_static(path: str, request: Request) -> Response:
        """分发 admin-ui 的静态文件：预渲染页面、``_app`` 资源与 SPA 回退页。"""
        relative = path.strip("/")
        if path.endswith("/") and relative:
            # 只有 /admin/ 保留尾斜杠；其余带尾斜杠的地址 308 去掉——预渲染页
            # 以相对路径引用 _app 资源，多一层斜杠会解析到不存在的子目录。
            query = request.url.query
            target = f"{ADMIN_PREFIX}/{relative}" + (f"?{query}" if query else "")
            return RedirectResponse(target, status_code=308)
        if _is_backend_only(relative):
            return _not_found()
        root = _dist_root()
        if root is None:
            return _not_found()
        return _serve(root, relative)