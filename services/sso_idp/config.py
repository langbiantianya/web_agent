"""测试用 SSO IdP 服务的运行时配置（V4.38）。

所有配置都来自环境变量：镜像里不带任何凭据，compose 通过 environment 注入。
默认值只面向本地开发（``http://127.0.0.1:8007``），部署时用环境变量覆盖。
"""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env(name: str, default: str = "") -> str:
    """读一个环境变量并去掉首尾空白。"""
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class SsoIdpConfig:
    """测试用 SSO IdP 的配置。

    ``issuer`` 是**后端（client / admin-web 容器）**访问本服务的地址，必须与
    OAuth provider 里配置的 ``issuer`` 完全一致；``public_base_url`` 是**浏览器**
    地址栏可达的地址，授权端点用它拼。两者在容器部署里通常不同：前者是
    compose 服务名（``http://sso-idp:8007``），后者是宿主机公开地址
    （``http://192.168.5.24:8007``）。
    """

    issuer: str = "http://127.0.0.1:8007"
    public_base_url: str = "http://127.0.0.1:8007"
    client_id: str = "web-agent"
    client_secret: str = "sso-secret"
    redirect_uris: tuple[str, ...] = ()
    code_ttl_seconds: int = 300
    id_token_ttl_seconds: int = 3600

    @property
    def authorization_endpoint(self) -> str:
        """浏览器登录页地址（discovery 文档里的 ``authorization_endpoint``）。"""
        return self.public_base_url.rstrip("/") + "/authorize"

    @property
    def token_endpoint(self) -> str:
        """code 换 token 的地址（后端容器访问）。"""
        return self.issuer.rstrip("/") + "/token"

    @property
    def jwks_uri(self) -> str:
        """ID Token 验签公钥地址（后端容器访问）。"""
        return self.issuer.rstrip("/") + "/jwks"

    @classmethod
    def from_env(cls) -> "SsoIdpConfig":
        """从环境变量构造配置。

        支持的变量：``SSO_IDP_ISSUER``、``SSO_IDP_PUBLIC_BASE_URL``、
        ``SSO_IDP_CLIENT_ID``、``SSO_IDP_CLIENT_SECRET``、
        ``SSO_IDP_ALLOWED_REDIRECT_URIS``（逗号分隔，精确匹配）、
        ``SSO_IDP_CODE_TTL_SECONDS``、``SSO_IDP_ID_TOKEN_TTL_SECONDS``。
        """
        issuer = _env("SSO_IDP_ISSUER", "http://127.0.0.1:8007").rstrip("/")
        public = _env("SSO_IDP_PUBLIC_BASE_URL", issuer).rstrip("/")
        raw_redirects = _env("SSO_IDP_ALLOWED_REDIRECT_URIS")
        redirects = tuple(item.strip() for item in raw_redirects.split(",") if item.strip())
        return cls(
            issuer=issuer,
            public_base_url=public,
            client_id=_env("SSO_IDP_CLIENT_ID", "web-agent"),
            client_secret=_env("SSO_IDP_CLIENT_SECRET", "sso-secret"),
            redirect_uris=redirects,
            code_ttl_seconds=int(_env("SSO_IDP_CODE_TTL_SECONDS", "300") or "300"),
            id_token_ttl_seconds=int(_env("SSO_IDP_ID_TOKEN_TTL_SECONDS", "3600") or "3600"),
        )
