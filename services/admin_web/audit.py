"""后台敏感操作审计写入。"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.admin_control import AdminAuditEvent
from services.admin_web.accounts import AdminPrincipal

logger = logging.getLogger(__name__)


def _safe_detail(detail: dict[str, Any] | None) -> dict[str, Any] | None:
    """只保留短标量字段，阻止正文与凭据进入审计 JSON。"""
    if not detail:
        return None
    blocked = {
        "password",
        "password_hash",
        "csrf",
        "csrf_token",
        "session",
        "session_token",
        "email",
        "phone",
        "secret",
        "api_key",
    }
    safe: dict[str, Any] = {}
    for key, value in detail.items():
        if key.lower() in blocked:
            continue
        if isinstance(value, (str, int, bool)) or value is None:
            safe[key] = value
        elif isinstance(value, (list, tuple)):
            safe[key] = [
                item
                for item in value[:100]
                if isinstance(item, (str, int, bool))
            ]
    return safe


def _audit_row(
    *,
    actor_kind: str,
    actor_id: int | None,
    actor_username: str,
    action: str,
    target_type: str,
    target_id: str,
    outcome: str = "success",
    tenant_id: str | None = None,
    detail: dict[str, Any] | None = None,
    trace_id: str | None = None,
) -> AdminAuditEvent:
    """构造一条脱敏后的审计行（不绑定会话）。"""
    return AdminAuditEvent(
        actor_kind=actor_kind,
        actor_id=actor_id,
        actor_username=actor_username[:64],
        tenant_id=tenant_id,
        action=action[:128],
        target_type=target_type[:64],
        target_id=target_id[:128],
        outcome=outcome[:16],
        detail=_safe_detail(detail),
        trace_id=trace_id[:64] if trace_id else None,
    )


async def record_admin_audit(
    db: AsyncSession,
    *,
    actor_kind: str,
    actor_id: int | None,
    actor_username: str,
    action: str,
    target_type: str,
    target_id: str,
    outcome: str = "success",
    tenant_id: str | None = None,
    detail: dict[str, Any] | None = None,
    trace_id: str | None = None,
) -> AdminAuditEvent:
    """向当前事务追加一条脱敏审计记录。"""
    row = _audit_row(
        actor_kind=actor_kind,
        actor_id=actor_id,
        actor_username=actor_username,
        action=action,
        target_type=target_type,
        target_id=target_id,
        outcome=outcome,
        tenant_id=tenant_id,
        detail=detail,
        trace_id=trace_id,
    )
    db.add(row)
    await db.flush()
    return row


async def record_admin_audit_detached(
    *,
    actor_kind: str,
    actor_id: int | None,
    actor_username: str,
    action: str,
    target_type: str,
    target_id: str,
    outcome: str = "success",
    tenant_id: str | None = None,
    detail: dict[str, Any] | None = None,
    trace_id: str | None = None,
) -> AdminAuditEvent | None:
    """用独立会话/事务写入一条审计记录（审查 I16）。

    业务事务因唯一键/外键冲突回滚后，同事务写的审计会被一起抹掉，失败事件
    在审计里查不到。这种失败路径改用独立会话提交，不随业务回滚消失。

    审计写入失败只记日志、不向调用方抛：失败路径的响应仍应是原来的业务
    错误，不能因为审计库抖动变成 500。
    """
    from services.admin_web.db import AdminSessionLocal

    row = _audit_row(
        actor_kind=actor_kind,
        actor_id=actor_id,
        actor_username=actor_username,
        action=action,
        target_type=target_type,
        target_id=target_id,
        outcome=outcome,
        tenant_id=tenant_id,
        detail=detail,
        trace_id=trace_id,
    )
    try:
        async with AdminSessionLocal() as db:
            db.add(row)
            await db.commit()
        return row
    except Exception:  # noqa: BLE001 - 审计失败不能覆盖业务错误
        logger.exception("独立会话写入审计失败 action=%s target=%s", action, target_id)
        return None


async def audit_principal_action_detached(
    principal: AdminPrincipal,
    *,
    action: str,
    target_type: str,
    target_id: str,
    outcome: str = "success",
    tenant_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> AdminAuditEvent | None:
    """从已验证后台主体用独立会话写入审计记录。"""
    return await record_admin_audit_detached(
        actor_kind=principal.kind,
        actor_id=principal.principal_id,
        actor_username=principal.username,
        action=action,
        target_type=target_type,
        target_id=target_id,
        outcome=outcome,
        tenant_id=tenant_id,
        detail=detail,
    )


async def audit_principal_action(
    db: AsyncSession,
    principal: AdminPrincipal,
    *,
    action: str,
    target_type: str,
    target_id: str,
    outcome: str = "success",
    tenant_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> AdminAuditEvent:
    """从已验证后台主体写入审计记录。"""
    return await record_admin_audit(
        db,
        actor_kind=principal.kind,
        actor_id=principal.principal_id,
        actor_username=principal.username,
        action=action,
        target_type=target_type,
        target_id=target_id,
        outcome=outcome,
        tenant_id=tenant_id,
        detail=detail,
    )
