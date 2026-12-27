"""跨业务域共用的请求处理辅助。

原先是 ``app.py`` 里的私有函数，拆包后被多个路由模块用到，因此提升为
公开 API 并集中到一处——集中在这里才能避免路由模块反向 import
``app.py``（那会造成循环导入）。
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import sqlalchemy as sa
from ludic.web import Request
from sqlalchemy.exc import IntegrityError
from starlette.responses import JSONResponse, RedirectResponse

from app.config.settings import settings
from app.core.admin_access import (
    can_access_page,
    can_access_resource as _can_access_resource,
    can_show_component,
    default_tenant,
    resolve_tenant_scope,
)
from app.models.admin_control import (
    AdminSession,
    AdminUiPreference,
    SuperAdminSession,
)
from app.models.base import utcnow
from services.admin_web.accounts import (
    AdminPrincipal,
    resolve_admin_session,
    resolve_super_admin_session,
    verify_session_csrf,
)
from services.admin_web.db import AdminSessionLocal
from services.admin_web.security import (
    clear_admin_cookies,
    clear_super_admin_cookies,
    csrf_matches,
    request_csrf_cookie,
    request_session_token,
)


def json_response_no_store(
    payload: dict[str, Any],
    status_code: int = 200,
) -> JSONResponse:
    """返回禁止中间层缓存的 JSON，供含凭据或探测结果的接口复用。"""
    response = JSONResponse(payload, status_code=status_code)
    response.headers["Cache-Control"] = "no-store"
    return response


def origin_ok(request: Request) -> bool:
    """对 POST 请求执行同源或白名单 Origin 校验。"""
    origin = request.headers.get("origin")
    if not origin:
        return True
    allowed = {item.rstrip("/") for item in settings.auth_allowed_origins}
    if allowed:
        return origin.rstrip("/") in allowed
    expected = f"{request.url.scheme}://{request.headers.get('host', '')}"
    return origin.rstrip("/") == expected.rstrip("/")


def safe_next(raw: str | None) -> str:
    """只接受 /admin 内部路径。"""
    value = (raw or "/admin/").strip()
    if (
        not value.startswith("/admin/")
        or value.startswith("//")
        or "\\" in value
        or any(ord(ch) < 32 for ch in value)
    ):
        return "/admin/"
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc:
        return "/admin/"
    return value


def callback_uri(provider_code: str) -> str:
    """构造固定 admin OAuth callback URL。"""
    base = settings.admin_public_base_url.rstrip("/")
    if not base:
        base = "http://localhost:8001/admin"
    return f"{base}/auth/oauth/{quote(provider_code, safe='')}/callback"


def append_query(url: str, **params: str | None) -> str:
    """保留 endpoint query 并追加 OAuth 参数。"""
    parsed = urlsplit(url)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    query.extend((key, value) for key, value in params.items() if value is not None)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))


async def principal_of(db, request: Request) -> AdminPrincipal | None:
    """解析 OAuth/平台超级管理员 Session；双 Session 同时存在时拒绝。"""
    oauth_principal = await resolve_admin_session(
        db, request_session_token(request)
    )
    super_principal = await resolve_super_admin_session(
        db, request_session_token(request, super_admin=True)
    )
    if oauth_principal and super_principal:
        # 两个身份链同时出现时无法判断调用者意图，必须让双方重新认证。
        await db.execute(
            sa.update(AdminSession)
            .where(AdminSession.id == oauth_principal.session_id)
            .values(revoked_at=utcnow())
        )
        await db.execute(
            sa.update(SuperAdminSession)
            .where(SuperAdminSession.id == super_principal.session_id)
            .values(revoked_at=utcnow())
        )
        await db.commit()
        return None
    return oauth_principal or super_principal


async def preference_of(db, principal: AdminPrincipal) -> AdminUiPreference:
    """读取或创建管理员主题偏好。

    **并发首访**：SSG 之后浏览器会同时发出布局的 ``GET /admin/api/session`` 与
    页面的 ``GET /admin/api/dashboard``——两个请求各自读到「还没有偏好行」，
    都去插一条，后到的那条会撞上 ``(principal_kind, principal_id)`` 唯一键
    （表现为登录后的第一个页面 500）。所以把那次 ``IntegrityError`` 当成
    「另一个请求刚插好了」：回滚后重新读出来即可。
    """
    kind = "platform_super_admin" if principal.is_platform_super_admin else "oauth_admin"
    pref = await db.get(AdminUiPreference, (kind, principal.principal_id))
    if pref is None:
        pref = AdminUiPreference(
            principal_kind=kind,
            principal_id=principal.principal_id,
            theme=settings.admin_ui_default_theme,
            color_mode="system",
            density="comfortable",
        )
        db.add(pref)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            pref = await db.get(AdminUiPreference, (kind, principal.principal_id))
            if pref is None:
                raise
        else:
            await db.refresh(pref)
    return pref


async def authenticated(
    request: Request,
) -> tuple[object, AdminPrincipal, AdminUiPreference, str]:
    """为页面处理函数读取 DB、主体、偏好和 CSRF。"""
    db = AdminSessionLocal()
    principal = await principal_of(db, request)
    if principal is None:
        await db.close()
        raise PermissionError("admin_login_required")
    pref = await preference_of(db, principal)
    csrf = request_csrf_cookie(
        request, super_admin=principal.is_platform_super_admin
    ) or ""
    return db, principal, pref, csrf


async def require_csrf(
    db, request: Request, principal: AdminPrincipal, form
) -> bool:
    """验证 Cookie、表单与数据库 Session 三方 CSRF。"""
    form_token = str(form.get("csrf_token") or "")
    if not csrf_matches(
        request_csrf_cookie(
            request, super_admin=principal.is_platform_super_admin
        ),
        form_token,
    ):
        return False
    return await verify_session_csrf(db, principal, form_token)


def login_redirect(message: str) -> RedirectResponse:
    """统一跳回登录页。"""
    return RedirectResponse(f"/admin/login?error={quote(message)}", status_code=303)


async def with_auth(request: Request):
    """包装认证读取并清理数据库会话。"""
    try:
        return await authenticated(request)
    except PermissionError:
        return None


def unauthorized() -> RedirectResponse:
    """匿名或冲突会话统一回登录，并清除两条管理员 Cookie 链。"""
    response = RedirectResponse("/admin/login", status_code=303)
    clear_admin_cookies(response)
    clear_super_admin_cookies(response)
    return response


def tenant_id_of(principal: AdminPrincipal, raw: object = None) -> str:
    """返回后台主体当前操作的租户。

    统一走 :func:`app.core.admin_access.resolve_tenant_scope`（审查 I13）：
    平台超级管理员可以显式指定租户（缺省落默认租户），租户管理员只能用自己
    的租户。越权/非法指定由调用方翻译成自己的错误形状——请求内入口用
    :func:`services.admin_web.api_support.tenant_of`。
    """
    return resolve_tenant_scope(principal, raw) or default_tenant()


def as_bool(value: object, default: bool = False) -> bool:
    """把 HTML 表单值规范成布尔值。"""
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def csv_list(value: object) -> list[str]:
    """解析逗号分隔的多值表单字段。"""
    return [
        item.strip()
        for item in str(value or "").replace("\n", ",").split(",")
        if item.strip()
    ]


def json_object(value: object) -> dict:
    """解析必须是 JSON object 的表单字段。"""
    parsed = json.loads(str(value or "{}"))
    if not isinstance(parsed, dict):
        raise ValueError("json_object_required")
    return parsed


async def can_access_resource(
    db,
    principal: AdminPrincipal,
    *,
    page_code: str,
    component_code: str = "",
    write: bool = False,
) -> bool:
    """管理面资源访问的**唯一**判定入口（实现见 :mod:`app.core.admin_access`）。

    这里只做一层转发：判定口径放在 core，遗留的 FastAPI 层也调同一份，
    两套管理面 API 不会各答各的。
    """
    return await _can_access_resource(
        db,
        principal,
        page_code=page_code,
        component_code=component_code,
        write=write,
    )


async def can_edit_resource(
    db, principal: AdminPrincipal, *, page_code: str, component_code: str
) -> bool:
    """同时检查页面可见性与写组件权限（:func:`can_access_resource` 的写口径）。"""
    return await can_access_resource(
        db, principal, page_code=page_code, component_code=component_code, write=True
    )


__all__ = [
    "origin_ok",
    "safe_next",
    "callback_uri",
    "append_query",
    "principal_of",
    "preference_of",
    "authenticated",
    "with_auth",
    "require_csrf",
    "login_redirect",
    "unauthorized",
    "tenant_id_of",
    "as_bool",
    "csv_list",
    "json_object",
    "can_access_resource",
    "can_edit_resource",
]
