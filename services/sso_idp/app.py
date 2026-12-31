"""测试用 SSO IdP 服务（V4.38）。

它是**独立的** FastAPI 服务：给 admin 与 client 的 SSO 登录提供一条真实的
OpenID Connect 授权码流程（authorization code + PKCE S256），用来验证两边
的 OIDC 接入是否真的能跑通，而不是只依赖 ``MOCK_SSO_ENABLED`` 的模拟登录。

- 只有两个固定账户：``user01``（普通用户，客户端 SSO）与 ``admin``（管理端
  管理员，带 ``groups: ["admin"]`` 供管理端角色映射使用），口令都是 ``666666``；
- ID Token 用 RS256 签名，公钥在 ``/jwks``；
- authorization code 存在进程内存里：一次性、短 TTL、重启即失效；签名密钥
  每次启动重新生成；
- **不是生产 IdP**：口令固定且公开、无持久化、无多客户端管理。只用于测试
  与演示环境（生产环境不要部署它，或至少不要把端口暴露到不可信网络）。

容器部署见 ``services/sso_idp/Dockerfile`` 与 ``deploy/docker-compose.stack.yml``。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from services.sso_idp.config import SsoIdpConfig

#: 两个测试账户的固定口令（见模块说明）。
TEST_PASSWORD = "666666"

#: 固定测试账户表。``groups`` 是管理端角色映射读取的 claim（默认 ``groups``）。
ACCOUNTS: dict[str, dict[str, Any]] = {
    "user01": {
        "password": TEST_PASSWORD,
        "name": "测试用户 user01",
        "email": "user01@example.test",
        "groups": [],
    },
    "admin": {
        "password": TEST_PASSWORD,
        "name": "测试管理员 admin",
        "email": "admin@example.test",
        "groups": ["admin"],
    },
}


@dataclass
class _AuthorizationCode:
    """一次授权码流程的待兑换记录（内存态）。"""

    client_id: str
    redirect_uri: str
    nonce: str
    code_challenge: str
    username: str
    scope: str
    expires_at: float


@dataclass
class _IdpState:
    """进程内的授权码表与签名密钥。"""

    private_key: Any
    public_jwk: dict[str, Any]
    codes: dict[str, _AuthorizationCode] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


def _generate_signing_key() -> tuple[Any, dict[str, Any]]:
    """生成 RS256 签名密钥与对应的 JWKS 公钥条目（带 ``kid``）。"""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    thumbprint = hashlib.sha256(
        json.dumps(jwk, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    public_jwk = {
        **jwk,
        "kid": thumbprint[:16],
        "use": "sig",
        "alg": "RS256",
    }
    return private_key, public_jwk


def _b64url_no_pad(raw: bytes) -> str:
    """base64url 编码并去掉 ``=`` 填充（RFC 7636 的挑战/verifier 编码）。"""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _s256(verifier: str) -> str:
    """PKCE S256：``BASE64URL(SHA256(ASCII(code_verifier)))``。"""
    return _b64url_no_pad(hashlib.sha256(verifier.encode("ascii")).digest())


def _parse_form(body: bytes) -> dict[str, str]:
    """解析 ``application/x-www-form-urlencoded`` 请求体，同名取第一个值。"""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return {}
    pairs = parse_qsl(text, keep_blank_values=True)
    result: dict[str, str] = {}
    for key, value in pairs:
        result.setdefault(key, value)
    return result


def _append_query(url: str, **params: str) -> str:
    """保留 redirect_uri 原有的 query，再追加 OAuth 参数。"""
    parsed = urlsplit(url)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    query.extend((key, value) for key, value in params.items() if value)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))


def _oauth_error(error: str, description: str, status: int = 400) -> JSONResponse:
    """OAuth 2.0 风格的 token 端点错误响应（不缓存）。"""
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=status,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    """最小登录页 HTML（无外部资源，所有插值都由调用方先转义）。"""
    document = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ margin: 0; min-height: 100vh; display: grid; place-items: center;
         font: 15px/1.6 -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         background: #0d1117; color: #e6edf3; }}
  main {{ width: min(420px, 92vw); background: #161b22; border: 1px solid #30363d;
          border-radius: 10px; padding: 24px 28px; }}
  h1 {{ font-size: 18px; margin: 0 0 8px; }}
  .hint {{ color: #8b949e; font-size: 13px; margin: 0 0 16px; }}
  .hint code {{ color: #58a6ff; }}
  .error {{ background: #3d1d1d; border: 1px solid #f85149; color: #ffb4ad;
            border-radius: 6px; padding: 8px 10px; margin-bottom: 14px; font-size: 13px; }}
  label {{ display: block; margin-bottom: 12px; font-size: 13px; color: #8b949e; }}
  input[type=text], input[type=password] {{ width: 100%; box-sizing: border-box; margin-top: 4px;
    padding: 8px 10px; border-radius: 6px; border: 1px solid #30363d; background: #0d1117;
    color: #e6edf3; font-size: 14px; }}
  button {{ width: 100%; padding: 9px 12px; border: 0; border-radius: 6px; cursor: pointer;
            background: #238636; color: #fff; font-size: 14px; font-weight: 600; }}
</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>"""
    return HTMLResponse(document, status_code=status, headers={"Cache-Control": "no-store"})


def _usernames_hint() -> str:
    """账号列表提示（错误页用）。"""
    return "、".join(sorted(ACCOUNTS))


def _login_body(
    config: SsoIdpConfig,
    params: dict[str, str],
    *,
    error: str = "",
    username: str = "",
) -> str:
    """登录页正文：测试账号提示 + 错误提示 + 带回跳参数的登录表单。"""
    hidden_fields = (
        "response_type",
        "client_id",
        "redirect_uri",
        "state",
        "nonce",
        "code_challenge",
        "code_challenge_method",
        "scope",
    )
    hidden = "\n".join(
        f'  <input type="hidden" name="{name}" value="{html.escape(params.get(name, ""), quote=True)}">'
        for name in hidden_fields
    )
    error_html = f'<div class="error">{html.escape(error)}</div>' if error else ""
    return f"""<h1>测试 SSO IdP</h1>
<p class="hint">用于验证 admin 与 client 的 SSO 登录。可用账户：<code>user01</code>（普通用户）、<code>admin</code>（管理员），口令均为 <code>666666</code>。</p>
{error_html}
<form method="post" action="{html.escape(config.public_base_url.rstrip('/'), quote=True)}/authorize">
{hidden}
  <label>账号
    <input type="text" name="username" value="{html.escape(username, quote=True)}" autocomplete="username" autofocus>
  </label>
  <label>口令
    <input type="password" name="password" autocomplete="current-password">
  </label>
  <button type="submit">登录</button>
</form>"""


def _validate_authorize_params(
    config: SsoIdpConfig, params: dict[str, str]
) -> str | None:
    """校验授权请求参数；合法返回 None，否则返回错误说明（不重定向）。"""
    if params.get("client_id", "") != config.client_id:
        return "未知的 client_id。"
    redirect_uri = params.get("redirect_uri", "")
    if not redirect_uri or redirect_uri not in config.redirect_uris:
        return "redirect_uri 不在允许列表里。"
    if params.get("response_type", "") != "code":
        return "仅支持 response_type=code。"
    if not params.get("nonce", ""):
        return "缺少 nonce（OIDC 要求）。"
    if not params.get("code_challenge", ""):
        return "缺少 code_challenge（必须使用 PKCE）。"
    if params.get("code_challenge_method", "") != "S256":
        return "仅支持 code_challenge_method=S256。"
    return None


def _issue_code(
    state: _IdpState,
    config: SsoIdpConfig,
    params: dict[str, str],
    username: str,
) -> str:
    """签发一次性 authorization code 并顺手清掉过期记录。"""
    now = time.time()
    code = secrets.token_urlsafe(32)
    with state.lock:
        expired = [key for key, item in state.codes.items() if item.expires_at <= now]
        for key in expired:
            state.codes.pop(key, None)
        state.codes[code] = _AuthorizationCode(
            client_id=config.client_id,
            redirect_uri=params.get("redirect_uri", ""),
            nonce=params.get("nonce", ""),
            code_challenge=params.get("code_challenge", ""),
            username=username,
            scope=params.get("scope", "openid profile email"),
            expires_at=now + config.code_ttl_seconds,
        )
    return code


def _take_code(state: _IdpState, code: str) -> _AuthorizationCode | None:
    """取出并删除授权码（一次性）；过期的直接丢弃。"""
    now = time.time()
    with state.lock:
        record = state.codes.pop(code, None)
    if record is None or record.expires_at <= now:
        return None
    return record


def _id_token_claims(
    config: SsoIdpConfig, username: str, *, client_id: str, nonce: str, now: int
) -> dict[str, Any]:
    """按账户表生成 ID Token claims（含管理端角色映射用的 groups）。"""
    account = ACCOUNTS[username]
    return {
        "iss": config.issuer,
        "sub": username,
        "aud": client_id,
        "nonce": nonce,
        "iat": now,
        "nbf": now,
        "exp": now + config.id_token_ttl_seconds,
        "preferred_username": username,
        "name": account["name"],
        "email": account["email"],
        "email_verified": True,
        "groups": list(account["groups"]),
    }


def _discovery_document(config: SsoIdpConfig) -> dict[str, Any]:
    """OIDC discovery 文档（端点按后端可达地址 / 浏览器可达地址分别给出）。"""
    return {
        "issuer": config.issuer,
        "authorization_endpoint": config.authorization_endpoint,
        "token_endpoint": config.token_endpoint,
        "jwks_uri": config.jwks_uri,
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
        "scopes_supported": ["openid", "profile", "email"],
        "token_endpoint_auth_methods_supported": [
            "client_secret_basic",
            "client_secret_post",
        ],
        "code_challenge_methods_supported": ["S256"],
        "claims_supported": [
            "iss",
            "sub",
            "aud",
            "exp",
            "iat",
            "nbf",
            "nonce",
            "preferred_username",
            "name",
            "email",
            "email_verified",
            "groups",
        ],
    }


def _basic_credentials(header: str) -> tuple[str, str] | None:
    """解析 ``Authorization: Basic`` 头；格式不对返回 None。"""
    if not header.lower().startswith("basic "):
        return None
    try:
        decoded = base64.b64decode(header[6:].strip()).decode("utf-8")
    except Exception:
        return None
    if ":" not in decoded:
        return None
    client_id, secret = decoded.split(":", 1)
    return client_id, secret


def create_app(config: SsoIdpConfig | None = None) -> FastAPI:
    """构造 IdP 应用（测试可传入自己的配置，容器里用 ``from_env``）。"""
    cfg = config or SsoIdpConfig.from_env()
    private_key, public_jwk = _generate_signing_key()
    state = _IdpState(private_key=private_key, public_jwk=public_jwk)
    application = FastAPI(
        title="测试 SSO IdP",
        version="0.1.0",
        description="仅用于测试/演示的 OIDC 身份提供方：user01 与 admin，口令 666666。",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @application.get("/health")
    async def health() -> dict[str, str]:
        """探活端点（Docker healthcheck 用）。"""
        return {"status": "ok"}

    @application.get("/.well-known/openid-configuration")
    async def discovery() -> JSONResponse:
        """OIDC discovery：端点、issuer 与能力声明。"""
        return JSONResponse(_discovery_document(cfg))

    @application.get("/jwks")
    async def jwks() -> JSONResponse:
        """ID Token 验签公钥（JWKS，RS256）。"""
        return JSONResponse({"keys": [state.public_jwk]})

    @application.get("/authorize")
    async def authorize_get(request: Request) -> Response:
        """授权端点（GET）：校验参数后展示登录表单。"""
        params = dict(request.query_params)
        problem = _validate_authorize_params(cfg, params)
        if problem is not None:
            return _page(
                "测试 SSO IdP · 授权失败",
                f'<h1>授权请求无效</h1><div class="error">{html.escape(problem)}</div>',
                status=400,
            )
        return _page("测试 SSO IdP · 登录", _login_body(cfg, params))

    @application.post("/authorize")
    async def authorize_post(request: Request) -> Response:
        """授权端点（POST）：校验固定账号口令，签发一次性 code 并回跳。"""
        params = _parse_form(await request.body())
        problem = _validate_authorize_params(cfg, params)
        if problem is not None:
            return _page(
                "测试 SSO IdP · 授权失败",
                f'<h1>授权请求无效</h1><div class="error">{html.escape(problem)}</div>',
                status=400,
            )
        username = params.get("username", "").strip()
        password = params.get("password", "")
        account = ACCOUNTS.get(username)
        if account is None or not hmac.compare_digest(account["password"], password):
            return _page(
                "测试 SSO IdP · 登录失败",
                _login_body(
                    cfg,
                    params,
                    error=f"账号或口令不正确。可用账户：{_usernames_hint()}（口令均为 {TEST_PASSWORD}）。",
                    username=username,
                ),
                status=401,
            )
        code = _issue_code(state, cfg, params, username)
        target = _append_query(
            params["redirect_uri"], code=code, state=params.get("state", "")
        )
        return RedirectResponse(
            target, status_code=303, headers={"Cache-Control": "no-store"}
        )

    @application.post("/token")
    async def token(request: Request) -> Response:
        """token 端点：校验客户端凭据 + PKCE，签发 RS256 ID Token。"""
        form = _parse_form(await request.body())

        basic = _basic_credentials(request.headers.get("authorization", ""))
        if basic is not None:
            client_id, client_secret = basic
        else:
            client_id = form.get("client_id", "")
            client_secret = form.get("client_secret", "")
        if not (
            hmac.compare_digest(client_id, cfg.client_id)
            and hmac.compare_digest(client_secret, cfg.client_secret)
        ):
            return _oauth_error("invalid_client", "client authentication failed", status=401)

        if form.get("grant_type", "") != "authorization_code":
            return _oauth_error("unsupported_grant_type", "only authorization_code is supported")

        record = _take_code(state, form.get("code", ""))
        if record is None:
            return _oauth_error("invalid_grant", "authorization code is invalid or expired")
        if record.client_id != client_id:
            return _oauth_error("invalid_grant", "authorization code was issued to another client")
        if form.get("redirect_uri", "") != record.redirect_uri:
            return _oauth_error("invalid_grant", "redirect_uri mismatch")
        verifier = form.get("code_verifier", "")
        try:
            challenge = _s256(verifier) if verifier else ""
        except UnicodeEncodeError:
            challenge = ""
        if not verifier or not hmac.compare_digest(challenge, record.code_challenge):
            return _oauth_error("invalid_grant", "PKCE verification failed")

        now = int(time.time())
        claims = _id_token_claims(
            cfg,
            record.username,
            client_id=client_id,
            nonce=record.nonce,
            now=now,
        )
        id_token = jwt.encode(
            claims,
            state.private_key,
            algorithm="RS256",
            headers={"kid": state.public_jwk["kid"]},
        )
        return JSONResponse(
            {
                "access_token": secrets.token_urlsafe(32),
                "token_type": "Bearer",
                "expires_in": cfg.id_token_ttl_seconds,
                "scope": record.scope,
                "id_token": id_token,
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    return application


app = create_app()
