"""MySQL 同库部署的授权口径（S2）。

MySQL 的权限是各层级**并集**，而 ``REVOKE`` 只能在**同一层级**上撤销。所以：

- 库级 ``GRANT ... ON `db`.*`` 给的权限，逐表 ``REVOKE`` 撤不掉；
- 一旦授过库级，客户端账号就拿到了整个库——包括超管口令摘要所在的
  ``super_admin_account``。

这里钉死三件事：

1. 授权**逐表**发，不发库级；
2. 管理域表永远不授权；
3. 历史遗留的库级授权有**专门的撤销入口**（``revoke_role_on_database``）——
   MySQL 没有 PG 的 ``ALTER DEFAULT PRIVILEGES`` 等价物，防复发只能靠
   「不授库级 + 撤库级」。
"""

from __future__ import annotations

from app.core.db_grants import grant_app_role
from app.core.db_separation import (
    enforce_separation,
    mysql_database_grant_exists,
    revoke_default_privileges,
    revoke_role_on_database,
)


class FakeResult:
    """只提供 ``fetchall`` 的结果替身。"""

    def __init__(self, rows=None) -> None:
        self._rows = list(rows or [])

    def fetchall(self):
        return self._rows


class FakeDialect:
    """只暴露 ``name`` 的方言替身。"""

    def __init__(self, name: str = "mysql") -> None:
        self.name = name


class FakeUrl:
    """只暴露 ``database`` 的 URL 替身。"""

    def __init__(self, database: str = "webagent") -> None:
        self.database = database


class FakeEngine:
    """只暴露 ``url`` 的引擎替身。"""

    def __init__(self, database: str = "webagent") -> None:
        self.url = FakeUrl(database)


class FakeMysqlConn:
    """记录 SQL 的 MySQL 连接替身。"""

    def __init__(
        self,
        *,
        tables=None,
        grantees=None,
        readable=None,
        database: str = "webagent",
    ) -> None:
        self.statements: list[str] = []
        self.dialect = FakeDialect("mysql")
        self.engine = FakeEngine(database)
        self._tables = list(tables or [])
        self._grantees = list(grantees or [])
        self._readable = list(readable or [])

    def execute(self, statement, *args, **kwargs):
        text = str(statement)
        self.statements.append(text)
        if "information_schema.schema_privileges" in text:
            return FakeResult([(name,) for name in self._grantees])
        if "information_schema.schema_table_privileges" in text:
            return FakeResult([(name,) for name in self._readable])
        if "information_schema.tables" in text:
            return FakeResult([(name,) for name in self._tables])
        return FakeResult()


def test_mysql_grants_per_table_never_at_database_level():
    """MySQL 逐表授权，不发库级 GRANT。"""
    conn = FakeMysqlConn(tables=["app_user", "conversation"])
    granted = grant_app_role(conn, "webagent", {"app_user", "conversation"})

    assert granted == 2
    grants = [s for s in conn.statements if s.lower().startswith("grant")]
    assert len(grants) == 2
    assert all("`webagent`." in s for s in grants)
    # 库级授权的形状是 ``on `webagent`.*``——一条都不许有。
    assert not [s for s in conn.statements if "`webagent`.*" in s]


def test_mysql_grant_never_touches_admin_domain_tables():
    """管理域表（超管口令摘要等）永远不授给客户端账号。"""
    conn = FakeMysqlConn(
        tables=["app_user", "super_admin_account", "admin_user", "casbin_rule"]
    )
    granted = grant_app_role(
        conn,
        "webagent",
        {"app_user", "super_admin_account", "admin_user", "casbin_rule"},
    )

    assert granted == 1
    grants = [s for s in conn.statements if s.lower().startswith("grant")]
    assert len(grants) == 1
    assert "`app_user`" in grants[0]
    for table in ("super_admin_account", "admin_user", "casbin_rule"):
        assert f"`{table}`" not in grants[0]


def test_mysql_database_level_grant_is_detected_and_revoked():
    """历史遗留的库级授权有专门的撤销入口。"""
    conn = FakeMysqlConn(
        tables=["app_user", "super_admin_account"],
        grantees=["'webagent'@'%'"],
    )
    assert mysql_database_grant_exists(conn, "webagent") is True

    assert revoke_role_on_database(conn, "webagent") is True
    revokes = [s for s in conn.statements if s.lower().startswith("revoke")]
    assert any("`webagent`.*" in s for s in revokes), revokes


def test_mysql_database_level_revoke_covers_every_host_of_the_role():
    """同一个用户名有多个 host 的库级授权时，逐条撤干净、不碰别人。"""
    conn = FakeMysqlConn(
        tables=["app_user"],
        grantees=["'webagent'@'%'", "'webagent'@'localhost'", "'other'@'%'"],
    )
    assert revoke_role_on_database(conn, "webagent") is True
    revokes = [s for s in conn.statements if s.lower().startswith("revoke")]
    assert len(revokes) == 2
    assert all("'webagent'@" in s for s in revokes)
    assert any("@'localhost'" in s for s in revokes)
    assert not any("'other'" in s for s in revokes)


def test_mysql_database_level_grant_is_not_revoked_when_absent():
    """没有库级授权时不做无谓的 REVOKE。"""
    conn = FakeMysqlConn(tables=["app_user"], grantees=[])
    assert mysql_database_grant_exists(conn, "webagent") is False
    assert revoke_role_on_database(conn, "webagent") is False
    assert not [s for s in conn.statements if s.lower().startswith("revoke")]


def test_separation_revokes_database_level_grant_on_mysql():
    """分离流程要把库级授权一并撤掉，并写进报告。"""
    conn = FakeMysqlConn(
        tables=["app_user", "super_admin_account", "admin_user"],
        grantees=["'webagent'@'%'"],
        readable=["app_user"],
    )
    report = enforce_separation(conn, "webagent")

    assert report.database_grant_revoked is True
    assert report.granted == 1  # 只有 app_user 属于客户端域
    assert report.revoked == 2  # 管理域表逐表撤
    assert not [s for s in conn.statements if "`webagent`.*" in s and "grant" in s]


def test_mysql_has_no_default_privileges_equivalent():
    """MySQL 没有 ``ALTER DEFAULT PRIVILEGES`` 等价物（已核实）。

    防复发靠的是「不授库级」；历史遗留的库级授权由
    :func:`revoke_role_on_database` 收回。
    """
    conn = FakeMysqlConn(tables=["app_user"])
    assert revoke_default_privileges(conn, "webagent") is False
    assert not [s for s in conn.statements if "alter default" in s.lower()]
