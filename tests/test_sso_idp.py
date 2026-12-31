"""测试用 SSO IdP 服务（V4.38）：OIDC 授权码 + PKCE 全链路与边界。

用 ASGI 内存客户端直接打 ``services.sso_idp.app.create_app(...)``，不依赖
网络、数据库或容器。覆盖：discovery、登录页、两个固定账户、RS256 + JWKS
验签、PKCE、一次性 code、错误口令 / 错误客户端 / 错误 redirect_uri。
"""

from __future__ import annotations

import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest

from services.sso_idp.app import ACCOUNTS, TEST_PASSWORD, create_app
from services.sso_idp.config import SsoIdpConfig

CLIENT_REDIRECT = "http://192.168.5.24:8000/api/auth/oauth/sso-idp/callback"
ADMIN_REDIRECT = "http://192.168.5.24:8001/admin/auth/oauth/sso-idp/callback"
ISSUER = "http://sso-idp:8007"
PUBLIC = "http://192.168.5.24:8007"
CLIENT_ID = "web-agent"
CLIENT_SECRET = "sso-secret"


def _config(**overrides: object) -> SsoIdpConfig:
    """测试配置：容器内 issuer 与浏览器 public 地址故意不同。"""
    base: dict[str, object] = {
        "issuer": ISSUER,
        "public_base_url": PUBLIC,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uris": (CLIENT_REDIRECT, ADMIN_REDIRECT),
    }
    base.update(overrides)
    return SsoIdpConfig(**base)  # type: ignore[arg-type]


def _client(config: SsoIdpConfig | None = None) -> httpx.AsyncClient:
    """不自动跟随重定向的 ASGI 客户端（浏览器跳转要靠 303 Location 断言）。"""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(config or _config())),
        base_url=ISSUER,
        follow_redirects=False,
    )


def _pkce(verifier: str = "verifier-0123456789-abcdefghijklmnopqrstuvwxyz-ABCDEFG") -> tuple[str, str]:
    """生成 (code_verifier, S256 code_challenge)。"""
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return verifier, challenge


def _params(
    *,
    redirect_uri: str = CLIENT_REDIRECT,
    nonce: str = "nonce-1",
    state: str = "state-1",
    scope: str = "openid profile email",
) -> tuple[str, dict[str, str]]:
    """一组合法的授权请求参数（同时返回对应的 PKCE verifier）。"""
    verifier, challenge = _pkce()
    return verifier, {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": redirect_uri,
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "scope": scope,
    }


def _basic(client_id: str = CLIENT_ID, secret: str = CLIENT_SECRET) -> dict[str, str]:
    """HTTP Basic 客户端认证头。"""
    token = base64.b64encode(f"{client_id}:{secret}".encode()).decode("ascii")
    return {"Authorization": f"Basic {token}"}


async def _authorize(
    client: httpx.AsyncClient, params: dict[str, str], username: str, password: str
) -> httpx.Response:
    """提交登录表单（POST /authorize）。"""
    return await client.post(
        "/authorize",
        data={**params, "username": username, "password": password},
    )


async def _exchange(
    client: httpx.AsyncClient,
    *,
    code: str,
    verifier: str,
    redirect_uri: str = CLIENT_REDIRECT,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """用 authorization code + PKCE 换 token。"""
    return await client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": CLIENT_ID,
            "code_verifier": verifier,
        },
        headers=headers if headers is not None else _basic(),
    )


def test_accounts_are_the_two_fixed_test_accounts() -> None:
    """IdP 只提供 user01 与 admin 两个账户，口令都是 666666。"""
    assert TEST_PASSWORD == "666666"
    assert set(ACCOUNTS) == {"user01", "admin"}
    assert all(account["password"] == "666666" for account in ACCOUNTS.values())
    assert ACCOUNTS["admin"]["groups"] == ["admin"]
    assert ACCOUNTS["user01"]["groups"] == []


async def test_health_endpoint() -> None:
    """探活端点。"""
    client = _client()
    try:
        response = await client.get("/health")
    finally:
        await client.aclose()
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_discovery_document() -> None:
    """discovery：issuer 与后端端点用容器内地址，authorization_endpoint 用公开地址。"""
    client = _client()
    try:
        response = await client.get("/.well-known/openid-configuration")
    finally:
        await client.aclose()
    assert response.status_code == 200
    doc = response.json()
    assert doc["issuer"] == ISSUER
    assert doc["authorization_endpoint"] == PUBLIC + "/authorize"
    assert doc["token_endpoint"] == ISSUER + "/token"
    assert doc["jwks_uri"] == ISSUER + "/jwks"
    assert doc["response_types_supported"] == ["code"]
    assert doc["id_token_signing_alg_values_supported"] == ["RS256"]
    assert doc["code_challenge_methods_supported"] == ["S256"]
    assert "client_secret_basic" in doc["token_endpoint_auth_methods_supported"]
    assert "client_secret_post" in doc["token_endpoint_auth_methods_supported"]


async def test_authorize_get_renders_login_form_with_hidden_params() -> None:
    """授权端点 GET：展示登录表单，并把回跳参数放进隐藏字段。"""
    _verifier, params = _params()
    client = _client()
    try:
        response = await client.get("/authorize", params=params)
    finally:
        await client.aclose()
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert 'name="username"' in response.text
    assert 'name="password"' in response.text
    assert f'name="redirect_uri" value="{CLIENT_REDIRECT}"' in response.text
    assert 'name="code_challenge"' in response.text
    assert "user01" in response.text and "admin" in response.text
    # challenge 只该出现在隐藏字段的 value 里一次，不能泄露到提示文本里。
    assert response.text.count(params["code_challenge"]) == 1


async def test_full_flow_for_user01_issues_verifiable_id_token() -> None:
    """user01 完整授权码 + PKCE 流程 → 可用 JWKS 验签的 RS256 ID Token。"""
    verifier, params = _params(nonce="nonce-user01")
    client = _client()
    try:
        post = await _authorize(client, params, "user01", TEST_PASSWORD)
        assert post.status_code == 303, post.text
        location = post.headers["location"]
        assert location.startswith(CLIENT_REDIRECT + "?")
        query = parse_qs(urlsplit(location).query)
        assert query["state"] == ["state-1"]
        code = query["code"][0]

        token_resp = await _exchange(client, code=code, verifier=verifier)
        assert token_resp.status_code == 200, token_resp.text
        payload = token_resp.json()
        assert payload["token_type"] == "Bearer"
        assert payload["expires_in"] > 0
        id_token = payload["id_token"]

        jwks_resp = await client.get("/jwks")
        keys = jwks_resp.json()["keys"]
        assert len(keys) == 1 and keys[0]["kty"] == "RSA" and keys[0]["alg"] == "RS256"

        header = jwt.get_unverified_header(id_token)
        assert header["alg"] == "RS256"
        key = next(item for item in keys if item["kid"] == header["kid"])
        claims = jwt.decode(
            id_token,
            jwt.PyJWK(key).key,
            algorithms=["RS256"],
            audience=CLIENT_ID,
            issuer=ISSUER,
        )
        assert claims["sub"] == "user01"
        assert claims["preferred_username"] == "user01"
        assert claims["nonce"] == "nonce-user01"
        assert claims["email"] == "user01@example.test"
        assert claims["email_verified"] is True
        assert claims["groups"] == []
        assert claims["exp"] > claims["iat"]
        assert claims["nbf"] <= claims["iat"]
    finally:
        await client.aclose()


async def test_full_flow_for_admin_uses_admin_redirect_and_groups_claim() -> None:
    """admin 账户走管理端回调地址：ID Token 带 ``groups: ["admin"]`` 供角色映射。"""
    verifier, params = _params(redirect_uri=ADMIN_REDIRECT, nonce="nonce-admin")
    client = _client()
    try:
        post = await _authorize(client, params, "admin", TEST_PASSWORD)
        assert post.status_code == 303, post.text
        location = post.headers["location"]
        assert location.startswith(ADMIN_REDIRECT + "?")
        code = parse_qs(urlsplit(location).query)["code"][0]

        token_resp = await _exchange(
            client, code=code, verifier=verifier, redirect_uri=ADMIN_REDIRECT
        )
        assert token_resp.status_code == 200, token_resp.text
        id_token = token_resp.json()["id_token"]
        key = (await client.get("/jwks")).json()["keys"][0]
        claims = jwt.decode(
            id_token,
            jwt.PyJWK(key).key,
            algorithms=["RS256"],
            audience=CLIENT_ID,
            issuer=ISSUER,
        )
        assert claims["sub"] == "admin"
        assert claims["preferred_username"] == "admin"
        assert claims["groups"] == ["admin"]
    finally:
        await client.aclose()


async def test_token_endpoint_accepts_client_secret_post() -> None:
    """token 端点也支持 client_secret_post（凭据放在表单里）。"""
    verifier, params = _params()
    client = _client()
    try:
        post = await _authorize(client, params, "user01", TEST_PASSWORD)
        code = parse_qs(urlsplit(post.headers["location"]).query)["code"][0]
        response = await client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CLIENT_REDIRECT,
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "code_verifier": verifier,
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["id_token"]
    finally:
        await client.aclose()


@pytest.mark.parametrize("username,password", [("user01", "wrong"), ("admin", "6666666"), ("nobody", "666666")])
async def test_invalid_credentials_do_not_issue_code(username: str, password: str) -> None:
    """错误口令或未知账号：401 重新出表单，绝不重定向回客户端。"""
    _verifier, params = _params()
    client = _client()
    try:
        post = await _authorize(client, params, username, password)
    finally:
        await client.aclose()
    assert post.status_code == 401
    assert "location" not in post.headers
    assert "账号或口令不正确" in post.text
    assert 'name="username"' in post.text


async def test_unknown_redirect_uri_is_rejected_without_redirect() -> None:
    """redirect_uri 不在白名单：GET / POST 都是 400，且不重定向（防开放重定向）。"""
    _verifier, params = _params(redirect_uri="http://evil.example/callback")
    client = _client()
    try:
        get = await client.get("/authorize", params=params)
        post = await _authorize(client, params, "user01", TEST_PASSWORD)
    finally:
        await client.aclose()
    for response in (get, post):
        assert response.status_code == 400
        assert "location" not in response.headers
        assert "redirect_uri 不在允许列表" in response.text


async def test_unknown_client_id_is_rejected() -> None:
    """client_id 不匹配：400，不重定向。"""
    _verifier, params = _params()
    params["client_id"] = "some-other-client"
    client = _client()
    try:
        response = await client.get("/authorize", params=params)
    finally:
        await client.aclose()
    assert response.status_code == 400
    assert "location" not in response.headers
    assert "client_id" in response.text


@pytest.mark.parametrize(
    "patch,needle",
    [
        ({"nonce": ""}, "nonce"),
        ({"code_challenge": ""}, "code_challenge"),
        ({"code_challenge_method": "plain"}, "S256"),
        ({"response_type": "token"}, "response_type=code"),
    ],
)
async def test_missing_or_unsupported_oidc_params_are_rejected(
    patch: dict[str, str], needle: str
) -> None:
    """缺 nonce / 缺 PKCE / 非 S256 / 非 code 流一律 400。"""
    _verifier, params = _params()
    params.update(patch)
    client = _client()
    try:
        response = await client.get("/authorize", params=params)
    finally:
        await client.aclose()
    assert response.status_code == 400
    assert "location" not in response.headers
    assert needle in response.text


async def test_authorization_code_is_single_use() -> None:
    """同一个 code 第二次换 token → invalid_grant。"""
    verifier, params = _params()
    client = _client()
    try:
        post = await _authorize(client, params, "user01", TEST_PASSWORD)
        code = parse_qs(urlsplit(post.headers["location"]).query)["code"][0]
        first = await _exchange(client, code=code, verifier=verifier)
        assert first.status_code == 200
        second = await _exchange(client, code=code, verifier=verifier)
        assert second.status_code == 400
        assert second.json()["error"] == "invalid_grant"
    finally:
        await client.aclose()


async def test_pkce_mismatch_is_rejected() -> None:
    """code_verifier 与 code_challenge 不匹配 → invalid_grant。"""
    _verifier, params = _params()
    client = _client()
    try:
        post = await _authorize(client, params, "user01", TEST_PASSWORD)
        code = parse_qs(urlsplit(post.headers["location"]).query)["code"][0]
        response = await _exchange(client, code=code, verifier="not-the-right-verifier")
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"
        assert "PKCE" in response.json()["error_description"]
    finally:
        await client.aclose()


async def test_expired_code_is_rejected() -> None:
    """code 过期（TTL=0）后换 token → invalid_grant。"""
    verifier, params = _params()
    client = _client(_config(code_ttl_seconds=0))
    try:
        post = await _authorize(client, params, "user01", TEST_PASSWORD)
        code = parse_qs(urlsplit(post.headers["location"]).query)["code"][0]
        response = await _exchange(client, code=code, verifier=verifier)
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"
    finally:
        await client.aclose()


async def test_redirect_uri_mismatch_at_token_endpoint_is_rejected() -> None:
    """换 token 时的 redirect_uri 必须与授权时一致。"""
    verifier, params = _params()
    client = _client()
    try:
        post = await _authorize(client, params, "user01", TEST_PASSWORD)
        code = parse_qs(urlsplit(post.headers["location"]).query)["code"][0]
        response = await _exchange(
            client, code=code, verifier=verifier, redirect_uri=ADMIN_REDIRECT
        )
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_grant"
    finally:
        await client.aclose()


async def test_wrong_client_secret_is_rejected() -> None:
    """客户端凭据错误 → 401 invalid_client。"""
    verifier, params = _params()
    client = _client()
    try:
        post = await _authorize(client, params, "user01", TEST_PASSWORD)
        code = parse_qs(urlsplit(post.headers["location"]).query)["code"][0]
        response = await _exchange(
            client,
            code=code,
            verifier=verifier,
            headers=_basic(secret="wrong-secret"),
        )
        assert response.status_code == 401
        assert response.json()["error"] == "invalid_client"
    finally:
        await client.aclose()


async def test_unsupported_grant_type_is_rejected() -> None:
    """只支持 authorization_code。"""
    client = _client()
    try:
        response = await client.post(
            "/token",
            data={"grant_type": "client_credentials"},
            headers=_basic(),
        )
    finally:
        await client.aclose()
    assert response.status_code == 400
    assert response.json()["error"] == "unsupported_grant_type"
