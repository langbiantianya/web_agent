"""模拟 SSO（V4.31）：测试 / 演示环境专用的固定账号登录。

## 为什么需要

客户端（``services/client_ui``）的登录入口只认 OIDC 供应商（``oauth_provider``
表）。测试 / 演示部署上没有真实 IdP：登录页只会报「尚未配置登录供应商」，
验证台进不去。这里补一个**模拟**的身份入口，让部署方用固定账号直接登进来：

- 账号口令固定在部署配置里（``MOCK_SSO_USERNAME`` / ``MOCK_SSO_PASSWORD``，
  默认 ``user01`` / ``666666``）；
- 不跳转任何 IdP，校验通过即在本地 ``app_user`` 里找到（或建出）这个用户。

## 只有「身份来源」是假的

会话仍然是 ``user_session`` 里的服务端会话，Cookie 仍然是 ``wa_session`` +
``wa_csrf``，接口鉴权、CSRF、会话归属校验一行都不少；建出来的用户与 OIDC
首次登录建的本地用户是同一张表、同一个 ``status='active'``。拿它做端到端
验证，验的还是真实链路。

## 安全边界：默认关闭

``MOCK_SSO_ENABLED`` 默认 **false**：关闭时 ``GET /api/auth/providers`` 不列
``mock`` 供应商，``POST /api/auth/mock/login`` 一律 404。固定口令是公开值，
**生产 / 正式测试之外的环境不要打开**——打开等于把所有会话交出去。
"""

from __future__ import annotations

import hmac
import logging
import uuid

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import settings
from app.models.user import AppUser

logger = logging.getLogger(__name__)

#: 合成供应商的 code：不进 ``oauth_provider`` 表，只出现在 ``/api/auth/providers``。
MOCK_PROVIDER_CODE = "mock"
#: 登录页显示的名字（明确标出「测试」，别让人误以为是正式登录方式）。
MOCK_PROVIDER_DISPLAY_NAME = "模拟 SSO（测试）"


def mock_sso_enabled() -> bool:
    """模拟 SSO 是否启用：开关打开，且账号、口令都非空。"""
    return bool(
        settings.mock_sso_enabled
        and settings.mock_sso_username
        and settings.mock_sso_password
    )


def credentials_match(username: str, password: str) -> bool:
    """校验提交的账号口令是否与部署配置里的固定值一致。

    两项都走 :func:`hmac.compare_digest`（常量时间比较），并且都算完才给
    结论——不因为账号不对就提前返回，避免把「账号对不对」变成计时侧信道。
    """
    user_ok = hmac.compare_digest(
        username.encode("utf-8"), settings.mock_sso_username.encode("utf-8")
    )
    pass_ok = hmac.compare_digest(
        password.encode("utf-8"), settings.mock_sso_password.encode("utf-8")
    )
    return user_ok and pass_ok


async def provision_mock_user(db: AsyncSession) -> AppUser:
    """按固定账号找到或建出本地用户（幂等）。

    与 OIDC 的 ``provision_oidc_user`` 同一个目标：本地身份只有 ``app_user``
    一行。模拟 SSO 没有外部 ``(issuer, subject)``，按用户名找即可——固定账号
    只有一个。并发首次登录撞上唯一约束时，后到的一方读回先到的那一行。

    Returns:
        本地用户（``status`` 原样返回，由调用方决定是否放行）。
    """
    username = settings.mock_sso_username
    user = await db.scalar(sa.select(AppUser).where(AppUser.username == username))
    if user is not None:
        return user
    user = AppUser(id=str(uuid.uuid4()), username=username, status="active")
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        user = await db.scalar(
            sa.select(AppUser).where(AppUser.username == username)
        )
        if user is None:
            raise
        return user
    await db.refresh(user)
    return user