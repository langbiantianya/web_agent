"""迁移 0022：会话归属收紧的**失败 loudly**契约。

这条迁移会做一件有风险的事：把 ``owner_user_id`` 收紧为 NOT NULL 并删掉旧的
``user_id`` 列。如果库里还留着**无主**会话，收紧就会失败——那时候必须**停在
原地并说清楚怎么办**，而不是悄悄跳过、也不是把无主数据删掉。

所以这里测两件事：

1. 库里有无主会话 → 迁移**失败**，并且错误信息指向处置工具；
2. 库里没有无主会话 → 迁移**成功**，新约束与删列都落地。
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

#: 0022 的父版本（会话归属收紧之前的状态）。
PRE_REVISION = "b3f7c1d95ae2"


def _alembic(db_path: Path, target: str) -> subprocess.CompletedProcess:
    """对指定库文件跑一次 alembic。"""
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}",
    }
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", target],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _query(db_path: Path, sql: str) -> list[tuple]:
    """用独立连接查真实库结构。"""
    with closing(sqlite3.connect(db_path)) as conn:
        return list(conn.execute(sql))


@pytest.fixture
def legacy_db():
    """造一个停在 0022 之前的库。"""
    tmpdir = tempfile.mkdtemp(prefix="webagent_owner_migration_")
    db_path = Path(tmpdir) / "owner_migration.db"
    try:
        result = _alembic(db_path, PRE_REVISION)
        assert result.returncode == 0, result.stderr
        yield db_path
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _insert_conversation(
    db_path: Path, session_id: str, owner_user_id: str | None
) -> None:
    """按**旧结构**插一行会话（那时 user_id 还在、owner 可空）。"""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO app_user (id, tenant_id, username, status) "
            "VALUES (?, 'default', ?, 'active')",
            (owner_user_id or "00000000-0000-4000-8000-0000000fffff", f"u-{session_id}"),
        )
        conn.execute(
            "INSERT INTO conversation (session_id, tenant_id, owner_user_id, "
            "workflow_id, user_id, title, status) "
            "VALUES (?, 'default', ?, 1, 'legacy', '', 'active')",
            (session_id, owner_user_id),
        )
        conn.commit()


def test_migration_fails_loudly_when_orphans_exist(legacy_db: Path):
    """还有无主会话 → 迁移失败，并且说清楚该用什么工具处置。"""
    _insert_conversation(legacy_db, "sess-orphan", None)

    result = _alembic(legacy_db, "head")

    assert result.returncode != 0, "有无主会话时迁移居然成功了"
    combined = result.stdout + result.stderr
    assert "无主会话" in combined
    assert "conversation_owner_tools" in combined


def test_migration_succeeds_when_every_conversation_has_owner(legacy_db: Path):
    """没有无主会话 → 迁移通过，旧列删掉、归属列收紧为必填。"""
    owner = "00000000-0000-4000-8000-0000000aaaaa"
    _insert_conversation(legacy_db, "sess-owned", owner)

    result = _alembic(legacy_db, "head")
    assert result.returncode == 0, result.stderr

    columns = {
        row[1]: row for row in _query(legacy_db, "PRAGMA table_info(conversation)")
    }
    assert "user_id" not in columns
    # notnull 标志位：1 表示该列是 NOT NULL
    assert columns["owner_user_id"][3] == 1
    assert "owner_assigned_at" in columns
    assert "owner_assigned_by" in columns

    # 留痕表建出来了
    tables = {
        row[0]
        for row in _query(legacy_db, "SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "conversation_owner_event" in tables