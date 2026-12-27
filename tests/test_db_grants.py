"""同库部署的授权修复（V4.10）。

这几条用例钉住两件事：

1. **只判断「同一个库」**：同库同账号、同库不同账号都算同库；分库不算；
2. **分库时绝不授权**——让客户端账号能读管理端的表，正是「分库分账号」要
   禁止的事。

授权语句本身用替身连接验证：PG 走**逐表**授权，且只授权**当前账号拥有的表**
（PG 的 GRANT 要求授权者是 owner）。
"""

from __future__ import annotations

import pytest

from app.core.db_grants import (
    app_role_from_url,
    grant_app_role,
    same_database,
)


class FakeResult:
    def __init__(self, rows=None) -> None:
        self._rows = list(rows or [])

    def fetchall(self):
        return self._rows


class FakeDialect:
    """只暴露 ``name`` 的方言替身。"""

    def __init__(self, name: str = "postgresql") -> None:
        self.name = name


class FakeConnection:
    """记录执行过的 SQL 的替身连接。"""

    def __init__(self, tables=None, dialect: str = "postgresql") -> None:
        self.statements: list[str] = []
        self._tables = list(tables or [])
        self.dialect = FakeDialect(dialect)

    def execute(self, statement, *args, **kwargs):
        text = str(statement)
        self.statements.append(text)
        if "pg_depend" in text:
            # 序列查询：这个库没有序列，返回空。
            return FakeResult()
        if "pg_class" in text:
            return FakeResult([(name,) for name in self._tables])
        return FakeResult()


# --------------------------------------------------------------- 同库判定


def test_same_database_detects_shared_database_with_different_accounts():
    """同库不同账号是最需要被识别出来的那一种。"""
    app = "postgresql+psycopg://webagent:pw@192.168.5.23:5432/webagent"
    admin = "postgresql+psycopg://webagent_admin:pw@192.168.5.23:5432/webagent"
    assert same_database(app, admin) is True


def test_same_database_is_false_for_separate_databases():
    """分库不算同库——分库时不能授权。"""
    app = "postgresql+psycopg://webagent:pw@pg:5432/webagent"
    admin = "postgresql+psycopg://webagent_admin:pw@pg:5432/webagent_admin"
    assert same_database(app, admin) is False


def test_same_database_is_false_for_different_hosts_or_ports():
    """主机或端口不同就不是同一个库。"""
    assert same_database(
        "postgresql+psycopg://a:pw@pg1:5432/webagent",
        "postgresql+psycopg://b:pw@pg2:5432/webagent",
    ) is False
    assert same_database(
        "postgresql+psycopg://a:pw@pg:5432/webagent",
        "postgresql+psycopg://b:pw@pg:5433/webagent",
    ) is False


def test_same_database_ignores_empty_urls():
    """没配 URL 时不算同库——不能拿空串去授权。"""
    assert same_database("", "postgresql+psycopg://a:pw@pg/db") is False
    assert same_database("postgresql+psycopg://a:pw@pg/db", "") is False


def test_app_role_from_url():
    """从 URL 里取账号名。"""
    assert (
        app_role_from_url("postgresql+psycopg://webagent:pw@pg:5432/db")
        == "webagent"
    )
    assert app_role_from_url("postgresql+psycopg://pg:5432/db") == ""


# --------------------------------------------------------------- 授权


def test_postgres_grant_only_covers_owned_tables():
    """PG：只授权当前账号拥有的表，且逐表发 GRANT。"""
    conn = FakeConnection(tables=["conversation_owner_event", "conversation"])
    granted = grant_app_role(conn, "webagent")

    assert granted == 2
    grants = [s for s in conn.statements if s.lower().startswith("grant")]
    assert len(grants) == 2
    assert any('"conversation_owner_event"' in s for s in grants)
    assert all('"webagent"' in s for s in grants)
    assert all("select" in s.lower() for s in grants)


def test_postgres_grant_never_touches_sensitive_tables():
    """只授权**明确点名**的表——管理端的敏感表绝不能顺手授出去。

    管理账号拥有 ``super_admin_account``（口令摘要）与
    ``super_admin_password_reset``；把它们授给客户端账号等于把口令摘要交出去，
    直接违反部署要求。
    """
    conn = FakeConnection(tables=["conversation_owner_event", "super_admin_account"])
    granted = grant_app_role(conn, "webagent", {"conversation_owner_event"})

    assert granted == 1
    grants = [s for s in conn.statements if s.lower().startswith("grant")]
    assert len(grants) == 1
    assert "conversation_owner_event" in grants[0]
    assert "super_admin_account" not in grants[0]


def test_grant_is_noop_on_sqlite():
    """SQLite 单用户，没有账号隔离这回事。"""

    class _SqliteConn:
        def __init__(self) -> None:
            self.statements: list[str] = []
            self.dialect = FakeDialect("sqlite")

        def execute(self, statement, *args, **kwargs):
            self.statements.append(str(statement))
            return FakeResult()

    conn = _SqliteConn()
    assert grant_app_role(conn, "webagent") == 0
    assert conn.statements == []


# --------------------------------------------------------------- 入口接线


def test_entrypoint_grants_only_for_shared_database():
    """入口只在同库时授权；分库时一次都不调。"""
    from scripts import admin_entrypoint as entry

    calls: list[tuple[str, str]] = []

    def fake_granter(admin_url: str, app_url: str, *, new_tables=None) -> int:
        calls.append((admin_url, app_url))
        return 0

    code = _run(
        environ={
            "DATABASE_URL": "postgresql+psycopg://app:pw@pg:5432/webagent",
            "ADMIN_DATABASE_URL": "postgresql+psycopg://admin:pw@pg:5432/webagent_admin",
        },
        granter=fake_granter,
    )
    assert code == 0
    assert calls == []  # 分库：不授权

    calls.clear()
    code = _run(
        environ={
            "DATABASE_URL": "postgresql+psycopg://app:pw@pg:5432/webagent",
            "ADMIN_DATABASE_URL": "postgresql+psycopg://admin:pw@pg:5432/webagent",
        },
        granter=fake_granter,
    )
    assert code == 0
    assert len(calls) == 1


def _run(environ, granter):
    """跑一次入口（迁移与 exec 都是替身）。"""

    class _Result:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_runner(argv, env=None, **kwargs):
        return _Result()

    def fake_exec(program: str, args: list[str]) -> None:
        return None

    from scripts import admin_entrypoint as entry

    return entry.main(
        environ=environ,
        runner=fake_runner,
        exec_to=fake_exec,
        granter=granter,
        snapshot=lambda url: set(),
    )