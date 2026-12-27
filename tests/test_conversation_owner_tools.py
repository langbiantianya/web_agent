"""V4.10：会话归属的盘点、显式映射与归档工具。

这几条用例钉住工具的**契约**，尤其是三条硬约束：

1. **绝不按 username 自动认领**——映射文件里必须写不可变的 user id；
2. **必须显式**——文件里没点名的会话一律不动；
3. **每次改动都留痕**——写进 append-only 的 ``conversation_owner_event``。

**测试用的是「旧结构」的库**：存量无主会话只存在于**升级前**的库里（归属
字段收紧为必填之后，新的库根本插不进无主行）。所以这里在临时库里按旧结构
建出 ``conversation`` 表，再把工具指过去——这样测的正是工具要面对的那种数据。
"""

from __future__ import annotations

import json
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config.db import SessionLocal
from app.models.base import Base
from app.models.conversation import Conversation
from app.models.conversation_owner import (
    ACTION_ASSIGN,
    ACTION_EXPORT,
    ConversationOwnerEvent,
)
from app.models.message import Message
from app.models.user import AppUser
from app.models.workflow import Workflow
from scripts import conversation_owner_tools as tools

#: 升级前的 conversation 表：``owner_user_id`` 可空，另有旧的 ``user_id`` 列。
#: ``active_run_id`` 是 0030 新增的 ORM 列（审查 M1），保持可空以兼容旧库；
#: 这张表模拟的是「归属字段尚未收紧」的存量库，不是 0030 之前的库。
LEGACY_CONVERSATION_DDL = """
CREATE TABLE conversation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(64) NOT NULL,
    owner_user_id VARCHAR(36),
    workflow_id BIGINT NOT NULL,
    user_id VARCHAR(64),
    title VARCHAR(255),
    status VARCHAR(16) NOT NULL,
    context_summary TEXT,
    context_summary_upto_id BIGINT,
    active_run_id BIGINT,
    owner_assigned_at DATETIME,
    owner_assigned_by VARCHAR(64),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
)
"""


@pytest.fixture
async def legacy_session(tmp_path, monkeypatch):
    """给工具一个「旧结构」的临时库：里面能插无主会话。"""
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'legacy.db').as_posix()}",
        poolclass=NullPool,
    )

    async def _prepare():
        async with engine.begin() as conn:
            await conn.execute(sa.text(LEGACY_CONVERSATION_DDL))
        # 其余表按当前模型建（conversation 已存在，会被跳过）
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    await _prepare()
    factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(tools, "SessionLocal", factory)
    yield factory
    await engine.dispose()


async def _make_user(factory, username: str, tenant_id: str = "default") -> AppUser:
    """建一个本地用户。"""
    async with factory() as db:
        user = AppUser(
            id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"owner-tool:{tenant_id}:{username}")),
            tenant_id=tenant_id,
            username=username,
            status="active",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


async def _make_workflow(factory, code: str) -> Workflow:
    """建一个启用的工作流（会话要挂在它下面）。"""
    async with factory() as db:
        wf = Workflow(code=code, name=code, definition={}, enabled=1)
        db.add(wf)
        await db.commit()
        await db.refresh(wf)
        return wf


async def _make_orphan(factory, session_id: str, workflow_id: int, tenant_id: str = "default"):
    """直接插一行**无主**会话（模拟升级前的存量数据）。"""
    async with factory() as db:
        conn = Conversation(
            session_id=session_id,
            tenant_id=tenant_id,
            owner_user_id=None,
            workflow_id=workflow_id,
            title="",
        )
        db.add(conn)
        await db.commit()
        await db.refresh(conn)
        return conn


# --------------------------------------------------------------- 盘点


async def test_audit_lists_orphan_conversations(legacy_session, capsys):
    """盘点要能数出无主会话并列出明细。"""
    factory = legacy_session
    wf = await _make_workflow(factory, "wf-audit")
    await _make_orphan(factory, "sess-audit-1", wf.id)

    assert await tools._audit(tools.build_parser().parse_args(["audit"])) == 0
    out = capsys.readouterr().out
    assert "无主会话: 1" in out
    assert "sess-audit-1" in out


async def test_users_command_lists_user_ids(legacy_session, capsys):
    """users 子命令列出不可变的 user id——映射文件要用它。"""
    factory = legacy_session
    user = await _make_user(factory, "owner-tool-user")
    assert await tools._users(tools.build_parser().parse_args(["users"])) == 0
    out = capsys.readouterr().out
    assert user.id in out
    assert "owner-tool-user" in out


# --------------------------------------------------------------- 显式映射


async def test_assign_writes_owner_and_leaves_audit_trail(
    legacy_session, tmp_path, capsys
):
    """映射写入归属，并留下一条 append-only 的留痕。"""
    factory = legacy_session
    wf = await _make_workflow(factory, "wf-assign")
    user = await _make_user(factory, "assign-target")
    conv = await _make_orphan(factory, "sess-assign-1", wf.id)

    mapping = tmp_path / "map.json"
    mapping.write_text(json.dumps({"sess-assign-1": user.id}), encoding="utf-8")
    args = tools.build_parser().parse_args(
        [
            "assign",
            "--map",
            str(mapping),
            "--actor",
            "ops-alice",
            "--reason",
            "工单 #123",
        ]
    )
    assert await tools._assign(args) == 0
    assert "已写入归属: 1" in capsys.readouterr().out

    async with factory() as db:
        row = await db.get(Conversation, conv.id)
        assert row.owner_user_id == user.id
        assert row.owner_assigned_by == "ops-alice"
        assert row.owner_assigned_at is not None
        event = await db.scalar(
            sa.select(ConversationOwnerEvent).where(
                ConversationOwnerEvent.conversation_id == conv.id
            )
        )
        assert event is not None
        assert event.action == ACTION_ASSIGN
        assert event.to_user_id == user.id
        assert event.actor == "ops-alice"
        assert event.reason == "工单 #123"


async def test_assign_dry_run_does_not_write(legacy_session, tmp_path, capsys):
    """--dry-run 只校验并打印，不写库。"""
    factory = legacy_session
    wf = await _make_workflow(factory, "wf-dry")
    user = await _make_user(factory, "dry-target")
    conv = await _make_orphan(factory, "sess-dry-1", wf.id)

    mapping = tmp_path / "map.json"
    mapping.write_text(json.dumps({"sess-dry-1": user.id}), encoding="utf-8")
    args = tools.build_parser().parse_args(
        ["assign", "--map", str(mapping), "--dry-run"]
    )
    assert await tools._assign(args) == 0
    assert "[dry-run]" in capsys.readouterr().out

    async with factory() as db:
        row = await db.get(Conversation, conv.id)
        assert row.owner_user_id is None


async def test_assign_skips_already_owned_and_unknown_targets(
    legacy_session, tmp_path, capsys
):
    """已有归属的、用户不存在的——都要跳过而不是硬改。"""
    factory = legacy_session
    wf = await _make_workflow(factory, "wf-skip")
    owner = await _make_user(factory, "already-owner")
    conv = await _make_orphan(factory, "sess-skip-1", wf.id)

    # 先给它一个归属
    async with factory() as db:
        row = await db.get(Conversation, conv.id)
        row.owner_user_id = owner.id
        await db.commit()

    mapping = tmp_path / "map.json"
    mapping.write_text(
        json.dumps(
            {
                "sess-skip-1": owner.id,
                "sess-not-exist": owner.id,
            }
        ),
        encoding="utf-8",
    )
    args = tools.build_parser().parse_args(["assign", "--map", str(mapping)])
    assert await tools._assign(args) == 0
    err = capsys.readouterr().err
    assert "已有归属" in err
    assert "会话不存在" in err

    async with factory() as db:
        row = await db.get(Conversation, conv.id)
        assert row.owner_user_id == owner.id


async def test_assign_rejects_cross_tenant_mapping(legacy_session, tmp_path, capsys):
    """跨租户的映射必须被拒绝——归属不能跨租户乱指。"""
    factory = legacy_session
    wf = await _make_workflow(factory, "wf-cross")
    other = await _make_user(factory, "cross-other", tenant_id="tenant-b")
    conv = await _make_orphan(factory, "sess-cross-1", wf.id)

    mapping = tmp_path / "map.json"
    mapping.write_text(json.dumps({"sess-cross-1": other.id}), encoding="utf-8")
    args = tools.build_parser().parse_args(["assign", "--map", str(mapping)])
    assert await tools._assign(args) == 0
    assert "租户" in capsys.readouterr().err

    async with factory() as db:
        row = await db.get(Conversation, conv.id)
        assert row.owner_user_id is None


def test_mapping_file_must_be_string_to_string(tmp_path):
    """映射文件里出现列表或嵌套对象一律拒绝——那多半是写错了。"""
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"sess-1": ["user-1"]}), encoding="utf-8")
    with pytest.raises(SystemExit):
        tools._load_mapping(str(bad))

    not_object = tmp_path / "list.json"
    not_object.write_text(json.dumps(["sess-1"]), encoding="utf-8")
    with pytest.raises(SystemExit):
        tools._load_mapping(str(not_object))


# --------------------------------------------------------------- 归档


async def test_archive_exports_messages_and_removes_conversation(
    legacy_session, tmp_path, capsys
):
    """归档 = 导出（含消息正文）后把会话移出在线表，并留痕。"""
    factory = legacy_session
    wf = await _make_workflow(factory, "wf-archive")
    conv = await _make_orphan(factory, "sess-arch-1", wf.id)
    async with factory() as db:
        db.add(
            Message(
                conversation_id=conv.id,
                role="user",
                content="你好",
                status="done",
            )
        )
        await db.commit()

    out = tmp_path / "archive.json"
    args = tools.build_parser().parse_args(
        [
            "archive",
            "--out",
            str(out),
            "--actor",
            "ops",
            "--reason",
            "无归属证据",
            "--delete",
        ]
    )
    assert await tools._archive(args) == 0
    assert "已归档 1 条" in capsys.readouterr().out

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["conversations"][0]["session_id"] == "sess-arch-1"
    assert payload["conversations"][0]["messages"][0]["content"] == "你好"

    async with factory() as db:
        assert await db.get(Conversation, conv.id) is None
        messages = list(
            await db.scalars(
                sa.select(Message).where(Message.conversation_id == conv.id)
            )
        )
        assert messages == []
        event = await db.scalar(
            sa.select(ConversationOwnerEvent).where(
                ConversationOwnerEvent.session_id == "sess-arch-1"
            )
        )
        assert event is not None
        assert event.action == ACTION_EXPORT


async def test_archive_without_delete_only_exports(legacy_session, tmp_path, capsys):
    """不给 --delete 就只导出，不动库。"""
    factory = legacy_session
    wf = await _make_workflow(factory, "wf-export-only")
    conv = await _make_orphan(factory, "sess-export-1", wf.id)

    out = tmp_path / "export.json"
    args = tools.build_parser().parse_args(["archive", "--out", str(out)])
    assert await tools._archive(args) == 0
    assert "只导出不删除" in capsys.readouterr().out

    async with factory() as db:
        assert await db.get(Conversation, conv.id) is not None
    assert out.exists()


# --------------------------------------------------------------- 约束本身


async def test_conversation_requires_owner():
    """归属是必填的：没有 owner 的会话插不进去。"""
    async with SessionLocal() as db:
        wf = Workflow(code="wf-notnull", name="wf-notnull", definition={}, enabled=1)
        db.add(wf)
        await db.commit()
        await db.refresh(wf)

        db.add(
            Conversation(
                session_id="sess-notnull-1",
                tenant_id="default",
                owner_user_id=None,
                workflow_id=wf.id,
            )
        )
        with pytest.raises(sa.exc.IntegrityError):
            await db.commit()
        await db.rollback()