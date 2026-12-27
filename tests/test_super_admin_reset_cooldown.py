"""审查 I12：平台超管「忘记密码」的冷却限频必须按时间窗生效。

原先冷却判定只查 ``status == "pending"`` 的重置行，而每次重置结束都会把行
改成 ``activated`` / ``failed``——库里不再有 pending 行，判定形同死代码，
匿名攻击者可以反复把超管踢下线。现在按「最近一次重置记录的 requested_at」
判定，并补上按来源 IP 的滑窗限频。
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
import sqlalchemy as sa

from app.config.settings import settings
from app.models.admin_control import SuperAdminPasswordReset
from app.models.base import utcnow
from services.admin_web.accounts import (
    LoginError,
    create_super_admin_account,
    reset_super_admin_password,
)
from services.admin_web.db import AdminSessionLocal
from services.admin_web.notifications import DeliveryResult


def _sender(*, delivered: bool = True, raises: bool = False):
    """构造可控的密码通知器。"""

    async def send(*, username, email, phone, password):
        """按参数决定成功、失败或抛错。"""
        if raises:
            raise RuntimeError("smtp exploded")
        status = "sent" if delivered else "failed"
        return DeliveryResult(email_status=status, sms_status="skipped")

    return send


async def _new_account(db, **kwargs) -> object:
    """建一个密码可用的平台超管账号。"""
    tag = uuid.uuid4().hex[:8]
    account, _ = await create_super_admin_account(
        db,
        username=f"cooldown_{tag}",
        email=f"cooldown-{tag}@example.com",
        phone=None,
        password_sender=_sender(),
        **kwargs,
    )
    return account


async def test_activated_reset_still_starts_cooldown() -> None:
    """成功重置（行状态 activated）之后，冷却窗口内再次重置被拒绝。"""
    async with AdminSessionLocal() as db:
        account = await _new_account(db)
        reset, delivery = await reset_super_admin_password(
            db, account, reason="forgot_password", password_sender=_sender()
        )
        assert delivery.delivered
        assert reset.status == "activated"

        with pytest.raises(LoginError) as excinfo:
            await reset_super_admin_password(
                db, account, reason="forgot_password", password_sender=_sender()
            )
        assert str(excinfo.value) == "reset_rate_limited"


async def test_failed_reset_also_starts_cooldown() -> None:
    """投递失败（行状态 failed）同样计入冷却，攻击者不能靠失败无限重试。"""
    async with AdminSessionLocal() as db:
        account = await _new_account(db)
        reset, delivery = await reset_super_admin_password(
            db,
            account,
            reason="forgot_password",
            password_sender=_sender(delivered=False),
        )
        assert not delivery.delivered
        assert reset.status == "failed"

        with pytest.raises(LoginError) as excinfo:
            await reset_super_admin_password(
                db, account, reason="forgot_password", password_sender=_sender()
            )
        assert str(excinfo.value) == "reset_rate_limited"


async def test_cooldown_lifts_after_window() -> None:
    """超过冷却时间窗之后可以再次重置。"""
    async with AdminSessionLocal() as db:
        account = await _new_account(db)
        reset, _ = await reset_super_admin_password(
            db, account, reason="forgot_password", password_sender=_sender()
        )
        # 把上一次重置的时间推到窗口之外
        reset.requested_at = utcnow() - timedelta(
            seconds=settings.super_admin_reset_cooldown_seconds + 60
        )
        await db.commit()

        again, delivery = await reset_super_admin_password(
            db, account, reason="forgot_password", password_sender=_sender()
        )
        assert delivery.delivered
        assert again.status == "activated"


async def test_same_ip_sliding_window_limits_across_accounts(monkeypatch) -> None:
    """同一来源 IP 在窗口内超过次数上限后，即使换账号也被限频。"""
    monkeypatch.setattr(settings, "super_admin_reset_ip_limit", 2)
    ip_hash = f"ip-{uuid.uuid4().hex}"
    async with AdminSessionLocal() as db:
        first = await _new_account(db)
        second = await _new_account(db)
        third = await _new_account(db)
        for account in (first, second):
            await reset_super_admin_password(
                db,
                account,
                reason="forgot_password",
                requested_ip_hash=ip_hash,
                password_sender=_sender(),
            )
        with pytest.raises(LoginError) as excinfo:
            await reset_super_admin_password(
                db,
                third,
                reason="forgot_password",
                requested_ip_hash=ip_hash,
                password_sender=_sender(),
            )
        assert str(excinfo.value) == "reset_rate_limited"


async def test_sender_exception_marks_reset_failed_not_pending() -> None:
    """通知器抛异常时，记录收尾成 failed，不会留一行永远 pending 的数据。"""
    async with AdminSessionLocal() as db:
        account = await _new_account(db)
        with pytest.raises(RuntimeError):
            await reset_super_admin_password(
                db,
                account,
                reason="forgot_password",
                password_sender=_sender(raises=True),
            )
        statuses = list(
            await db.scalars(
                sa.select(SuperAdminPasswordReset.status).where(
                    SuperAdminPasswordReset.account_id == account.id
                )
            )
        )
        assert statuses == ["failed"]
