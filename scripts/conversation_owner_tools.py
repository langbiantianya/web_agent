"""会话归属的显式映射与归档工具（V4.10）。

## 它解决什么

``conversation.owner_user_id`` 现在是**必填**的：会话的归属者是不可变的
``app_user.id``。但升级前的老会话可能**无主**——那批数据是在「还无法证明
身份」的年代写进来的。系统不认得它们属于谁，于是这些会话既不属于任何人，
也不能被别人看到。

本工具提供**人工确认**的三条路径：

- ``audit``：盘点无主会话（计数 + 明细）；
- ``assign``：按**显式映射文件**把会话写到指定用户 id；
- ``archive``：把证明不了归属的会话导出归档（可选删除）。

## 三条硬约束

1. **绝不按 username 自动认领**。username 可被改名、可被复用——按 username
   自动认领等于把 A 的历史送给 B。映射文件里必须写**不可变的 user id**。
2. **必须显式**：``assign`` 只处理映射文件里点名的会话，文件里没有的一律不动。
3. **每次改动都留痕**：写进 ``conversation_owner_event``（append-only），
   记录谁、什么时候、把哪个会话从谁改成了谁、为什么。

## 为什么是命令行工具而不是后台页面

管理端（admin-web）与客户端是**两个库**：会话在客户端库，管理端连不上它
——也不该连（「分库分账号」就是为了不让管理端账号能读客户端数据）。
所以这个工具跑在**客户端库**这一侧，用运维身份执行。

## 用法

```bash
# 1) 盘点
python -m scripts.conversation_owner_tools audit

# 2) 看有哪些用户可用（拿 user id）
python -m scripts.conversation_owner_tools users

# 3) 按映射文件写入归属（先 --dry-run 看一遍）
python -m scripts.conversation_owner_tools assign --map mapping.json --dry-run
python -m scripts.conversation_owner_tools assign --map mapping.json --actor ops --reason "工单 #123"

# 4) 证明不了归属的导出归档
python -m scripts.conversation_owner_tools archive --out archive.json --actor ops --reason "无归属证据"
```

映射文件是一个 JSON 对象，形如::

    {"session-id-a": "user-id-1", "session-id-b": "user-id-2"}
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from app.config.db import SessionLocal, dispose_engine
from app.models.conversation import Conversation
from app.models.conversation_owner import (
    ACTION_ASSIGN,
    ACTION_EXPORT,
    ConversationOwnerEvent,
)
from app.models.message import Message
from app.models.user import AppUser
from app.models.base import utcnow


def _orphan_stmt():
    """构造「无主会话」的查询。

    在线表里**不留无主会话**：证明不了归属的走归档通道（导出后移出表），
    所以这里不需要再按归档标记过滤。
    """
    return (
        sa.select(Conversation)
        .where(Conversation.owner_user_id.is_(None))
        .order_by(Conversation.id)
    )


async def _audit(args: argparse.Namespace) -> int:
    """盘点无主会话。"""
    async with SessionLocal() as db:
        total = (
            await db.scalar(
                sa.select(sa.func.count()).select_from(Conversation)
            )
        ) or 0
        orphans = list(await db.scalars(_orphan_stmt()))
        print(f"会话总数: {total}")
        print(f"无主会话: {len(orphans)}")
        if args.json:
            print(
                json.dumps(
                    [
                        {
                            "id": row.id,
                            "sessionId": row.session_id,
                            "tenantId": row.tenant_id,
                            "workflowId": row.workflow_id,
                            "createdAt": str(row.created_at),
                        }
                        for row in orphans
                    ],
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            for row in orphans:
                print(
                    f"  id={row.id} session_id={row.session_id} "
                    f"tenant={row.tenant_id} created_at={row.created_at}"
                )
    return 0


async def _users(args: argparse.Namespace) -> int:
    """列出可用作归属目标的用户（取 user id 用）。"""
    async with SessionLocal() as db:
        rows = list(
            await db.scalars(
                sa.select(AppUser).order_by(AppUser.username)
            )
        )
        print(f"用户总数: {len(rows)}")
        for row in rows:
            print(
                f"  user_id={row.id} username={row.username} "
                f"tenant={row.tenant_id} status={row.status}"
            )
    return 0


def _load_mapping(path: str) -> dict[str, str]:
    """读映射文件：``{session_id: user_id}``。

    拒绝任何非「字符串 → 字符串」的形状：映射文件是**人工确认**的产物，
    里面出现列表或嵌套对象多半是写错了，静默跳过等于丢一条确认。
    """
    raw = Path(path).read_text(encoding="utf-8")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"映射文件不是合法 JSON：{exc}")
    if not isinstance(parsed, dict):
        raise SystemExit("映射文件必须是一个 JSON 对象：{session_id: user_id}")
    mapping: dict[str, str] = {}
    for key, value in parsed.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise SystemExit(
                f"映射文件的键与值都必须是字符串：{key!r} -> {value!r}"
            )
        key = key.strip()
        value = value.strip()
        if not key or not value:
            raise SystemExit(f"映射项不能有空值：{key!r} -> {value!r}")
        mapping[key] = value
    return mapping


async def _assign(args: argparse.Namespace) -> int:
    """按映射文件把会话写到指定用户。"""
    mapping = _load_mapping(args.map)
    actor = (args.actor or "ops").strip()[:64]
    reason = (args.reason or "").strip()[:255] or None
    now = utcnow()

    applied = 0
    skipped: list[str] = []
    async with SessionLocal() as db:
        for session_id, user_id in mapping.items():
            conv = await db.scalar(
                sa.select(Conversation).where(Conversation.session_id == session_id)
            )
            if conv is None:
                skipped.append(f"{session_id}: 会话不存在")
                continue
            if conv.owner_user_id is not None:
                skipped.append(f"{session_id}: 已有归属 {conv.owner_user_id}")
                continue
            owner = await db.get(AppUser, user_id)
            if owner is None:
                skipped.append(f"{session_id}: 用户 {user_id} 不存在")
                continue
            if owner.tenant_id != conv.tenant_id:
                skipped.append(
                    f"{session_id}: 用户 {user_id} 属于租户 {owner.tenant_id}，"
                    f"与会话租户 {conv.tenant_id} 不一致"
                )
                continue
            if args.dry_run:
                print(f"[dry-run] {session_id} -> {user_id}（{owner.username}）")
                applied += 1
                continue
            previous = conv.owner_user_id
            conv.owner_user_id = user_id
            conv.owner_assigned_at = now
            conv.owner_assigned_by = actor
            db.add(
                ConversationOwnerEvent(
                    conversation_id=conv.id,
                    session_id=conv.session_id,
                    tenant_id=conv.tenant_id,
                    action=ACTION_ASSIGN,
                    from_user_id=previous,
                    to_user_id=user_id,
                    actor=actor,
                    reason=reason,
                )
            )
            applied += 1
        if not args.dry_run:
            await db.commit()
    print(f"已写入归属: {applied}")
    for item in skipped:
        print(f"跳过：{item}", file=sys.stderr)
    return 0


async def _archive(args: argparse.Namespace) -> int:
    """导出无主会话并（可选）把它们移出在线表。

    删除是**显式选择**：``--delete`` 不给就只导出。导出内容是 JSON，
    供离线保存——先归档、后删除，顺序不能反。

    **为什么归档要删行**：归属字段已经收紧为必填，留着无主行就等于把
    「归属不明」这个既成事实继续留在表里。归档的含义正是「移出在线表」——
    数据保存在导出文件里，线上表里不再有归属不明的会话。

    导出会带上这些会话的**消息正文**（会话历史的事实来源）；``run`` 记录
    是运维事实，保留在线上，不随会话一起删。
    """
    actor = (args.actor or "ops").strip()[:64]
    reason = (args.reason or "").strip()[:255] or None
    now = utcnow()

    async with SessionLocal() as db:
        rows = list(await db.scalars(_orphan_stmt()))
        messages_by_conv: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            messages = list(
                await db.scalars(
                    sa.select(Message)
                    .where(Message.conversation_id == row.id)
                    .order_by(Message.id)
                )
            )
            messages_by_conv[row.id] = [
                {
                    "id": item.id,
                    "run_id": item.run_id,
                    "agent_code": item.agent_code,
                    "role": item.role,
                    "content": item.content,
                    "status": item.status,
                    "token_count": item.token_count,
                    "created_at": str(item.created_at) if item.created_at else None,
                }
                for item in messages
            ]
        payload = {
            "exportedAt": str(now),
            "actor": actor,
            "reason": reason,
            "conversations": [
                {
                    "id": row.id,
                    "session_id": row.session_id,
                    "tenant_id": row.tenant_id,
                    "workflow_id": row.workflow_id,
                    "title": row.title,
                    "status": row.status,
                    "created_at": str(row.created_at) if row.created_at else None,
                    "updated_at": str(row.updated_at) if row.updated_at else None,
                    "messages": messages_by_conv.get(row.id, []),
                }
                for row in rows
            ],
        }
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"已导出 {len(rows)} 条无主会话到 {out}")

        if not args.delete:
            print("未指定 --delete，只导出不删除")
            return 0

        for row in rows:
            # 留痕表引用的是 conversation_id，所以**先留痕、再删会话行**——
            # 顺序反了会让留痕指向一条已经不存在的会话。
            db.add(
                ConversationOwnerEvent(
                    conversation_id=row.id,
                    session_id=row.session_id,
                    tenant_id=row.tenant_id,
                    action=ACTION_EXPORT,
                    from_user_id=None,
                    to_user_id=None,
                    actor=actor,
                    reason=reason,
                )
            )
        if rows:
            conv_ids = [row.id for row in rows]
            await db.execute(
                sa.delete(Message).where(Message.conversation_id.in_(conv_ids))
            )
            await db.execute(
                sa.delete(Conversation).where(Conversation.id.in_(conv_ids))
            )
        await db.commit()
        print(f"已归档 {len(rows)} 条无主会话（数据已导出到 {out}）")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="python -m scripts.conversation_owner_tools",
        description="会话归属的盘点、显式映射与归档工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    audit = sub.add_parser("audit", help="盘点无主会话")
    audit.add_argument("--json", action="store_true", help="输出 JSON 明细")

    users = sub.add_parser("users", help="列出可用作归属目标的用户")

    assign = sub.add_parser("assign", help="按映射文件写入归属")
    assign.add_argument("--map", required=True, help="映射文件（JSON 对象）")
    assign.add_argument("--actor", default="ops", help="操作人标识")
    assign.add_argument("--reason", default="", help="为什么这样归属")
    assign.add_argument(
        "--dry-run", action="store_true", help="只校验并打印，不写库"
    )

    archive = sub.add_parser("archive", help="导出并归档无主会话")
    archive.add_argument("--out", required=True, help="导出文件路径（JSON）")
    archive.add_argument("--actor", default="ops", help="操作人标识")
    archive.add_argument("--reason", default="", help="为什么归档")
    archive.add_argument(
        "--delete", action="store_true", help="归档的同时把会话标记为已归档"
    )
    return parser


COMMANDS = {
    "audit": _audit,
    "users": _users,
    "assign": _assign,
    "archive": _archive,
}


def main(argv: list[str] | None = None) -> int:
    """入口。"""
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(COMMANDS[args.command](args))
    finally:
        asyncio.run(dispose_engine())


if __name__ == "__main__":
    raise SystemExit(main())