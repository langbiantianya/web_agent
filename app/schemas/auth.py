"""终端用户认证与 SSE ticket schema。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AuthProviderOut(BaseModel):
    """公开登录供应商信息，不包含任何 client secret。"""

    code: str
    display_name: str
    kind: str


class OriginPolicyOut(BaseModel):
    """客户端服务当前生效的同源校验策略（排查用，V4.38 起没有网关）。

    ``mode=allowlist`` 时 Python 按 ``AUTH_ALLOWED_ORIGINS`` 白名单比对浏览器
    发来的 Origin；``mode=host`` 时按请求自身的 ``scheme://Host`` 比对。
    V4.38 起 client-ui 是 SSG 静态站点、与客户端服务同源，浏览器直接调
    ``/api/*``，这个端点只用于部署排查。白名单里都是公开地址，不含用户数据。
    """

    mode: str
    origins: list[str]


class OAuthStartIn(BaseModel):
    """发起 OIDC 登录。"""

    return_to: str = Field(default="/", max_length=512)


class OAuthStartOut(BaseModel):
    """浏览器需要跳转的授权地址。"""

    authorization_url: str


class MockLoginIn(BaseModel):
    """模拟 SSO 登录请求（V4.31，仅测试 / 演示环境启用时可用）。"""

    username: str = Field(max_length=64)
    password: str = Field(max_length=128)


class UserOut(BaseModel):
    """当前用户允许回显的本地资料。"""

    username: str
    phone: str | None = None
    phone_verified: bool | None = None
    email: str | None = None
    email_verified: bool | None = None
    status: str


class LogoutOut(BaseModel):
    """登出结果。"""

    ok: bool = True
    revoked_sessions: int = 1


class SSETicketIn(BaseModel):
    """SSE ticket 必须绑定到当前用户拥有的 run。"""

    run_id: int = Field(ge=1, description="绑定到具体 run")


class SSETicketOut(BaseModel):
    ticket: str
    expires_in: int
    stream_base: str = "/api/runs"
