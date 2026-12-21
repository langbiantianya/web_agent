"""平台超级管理员的忘记密码路由。

登录页已迁到 SvelteKit，但「忘记密码」要在服务端发信并写审计，
因此保留为 Python 侧的认证动作，由 SvelteKit 登录页的表单直接提交。
"""

from __future__ import annotations

import hashlib
from typing import Any

import sqlalchemy as sa
from ludic.web import Request
from starlette.responses import RedirectResponse

from app.models.admin_control import SuperAdminAccount
from services.admin_web.accounts import LoginError, reset_super_admin_password
from services.admin_web.audit import record_admin_audit
from services.admin_web.common import login_redirect, origin_ok
from services.admin_web.db import AdminSessionLocal


def register(app: Any) -> None:
    """挂载忘记密码路由。"""

    @app.post("/admin/super-admin/forgot-password")
    async def forgot_password(request: Request):
        """向数据库已登记渠道发送随机新密码，响应不泄露账号状态。"""
        if not origin_ok(request):
            return login_redirect("invalid_origin")
        form = await request.form()
        username = str(form.get("username") or "").strip()
        async with AdminSessionLocal() as db:
            outcome = "accepted"
            reason = "account_missing"
            account = await db.scalar(
                sa.select(SuperAdminAccount).where(
                    SuperAdminAccount.username == username,
                    SuperAdminAccount.status == "active",
                )
            )
            if account is not None and (account.email or account.phone):
                try:
                    await reset_super_admin_password(
                        db,
                        account,
                        reason="forgot_password",
                        requested_ip_hash=hashlib.sha256(
                            (request.client.host if request.client else "").encode()
                        ).hexdigest(),
                        password_sender=app.state.admin_password_sender,
                    )
                    reason = "password_resent"
                except LoginError as exc:
                    reason = str(exc)
                    if reason == "reset_rate_limited":
                        outcome = "rate_limited"
            await record_admin_audit(
                db,
                actor_kind="anonymous",
                actor_id=None,
                actor_username=username,
                action="platform_admin.password.forgot",
                target_type="super_admin_account",
                target_id=username,
                outcome=outcome,
                detail={"reason": reason},
            )
            await db.commit()
        return RedirectResponse("/admin/login?notice=password_sent", status_code=303)
