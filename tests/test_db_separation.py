"""客户端账号与管理账号的权限域分离（V4.11）。

这几条用例钉住三件事：

1. **表的分类**：``admin_`` / ``super_admin_`` 前缀与授权表归管理域；
   客户端域表按名单登记；新表落到「未登记」并被单独挑出来（要求补登记）。
2. **操作的形状**：撤的是管理域表、授的是客户端域表，**一张表一张表**来，
   绝不出现「所有表」这种宽授权；序列单独处理（表上的权限不覆盖序列）。
3. **残留可读**：分离之后客户端账号若还能读管理域表，报告里必须出现
   leaks——体检不能只报「已完成」。
"""

from __future__ import annotations

import pytest

from app.core.db_separation import (
    ADMIN_DOMAIN_EXTRA_TABLES,
    CLIENT_DOMAIN_TABLES,
    CLIENT_READONLY_TABLES,
    classify_tables,
    enforce_separation,
    grant_role_on_tables,
    is_admin_domain_table,
    list_table_sequences,
    revoke_default_privileges,
    revoke_role_on_tables,
    role_readable_tables,
)


class FakeResult:
    def __init__(self, rows=None) -> None:
        self._rows = list(rows or [])

    def fetchall(self):
        return self._rows


class FakeDialect:
    def __init__(self, name: str = "postgresql") -> None:
        self.name = name


class FakeEngine:
    def __init__(self, url: str = "postgresql+psycopg://admin:pw@pg:5432/webagent") -> None:
        self.url = url


class FakeConnection:
    """按 SQL 关键字返回预置结果的替身连接。"""

    def __init__(
        self,
        *,
        tables=None,
        owned=None,
        sequences=None,
        readable=None,
        dialect: str = "postgresql",
    ) -> None:
        self.statements: list[str] = []
        self.dialect = FakeDialect(dialect)
        self.engine = FakeEngine()
        self._tables = list(tables or [])
        self._owned = list(owned if owned is not None else self._tables)
        self._sequences = list(sequences or [])
        self._readable = list(readable or [])

    def execute(self, statement, *args, **kwargs):
        text = str(statement)
        self.statements.append(text)
        if "information_schema.tables" in text:
            return FakeResult([(name,) for name in self._tables])
        if "pg_get_userbyid" in text:
            return FakeResult([(name,) for name in self._owned])
        if "pg_depend" in text:
            return FakeResult([(name,) for name in self._sequences])
        if "has_table_privilege" in text:
            return FakeResult([(name,) for name in self._readable])
        return FakeResult()


# --------------------------------------------------------------- 表分类


def test_admin_domain_covers_prefixed_tables():
    """``admin_`` / ``super_admin_`` 前缀的表归管理域。"""
    assert is_admin_domain_table("admin_user") is True
    assert is_admin_domain_table("admin_session") is True
    assert is_admin_domain_table("super_admin_account") is True
    assert is_admin_domain_table("super_admin_password_reset") is True
    assert is_admin_domain_table("admin_audit_event") is True


def test_admin_domain_covers_authorization_tables():
    """授权表没有前缀规则，必须显式登记。"""
    for table in ADMIN_DOMAIN_EXTRA_TABLES:
        assert is_admin_domain_table(table) is True
    assert "casbin_rule" in ADMIN_DOMAIN_EXTRA_TABLES
    assert "oauth_role_mapping" in ADMIN_DOMAIN_EXTRA_TABLES
    assert "authz_policy_version" in ADMIN_DOMAIN_EXTRA_TABLES
    # V4.30：tool_setting 只有工具名与开关，不是管理域表——客户端运行期要读它
    # （app/core/tools.py::_disabled_tool_names 的停用兜底），回归钉死它别被划回
    # 管理域（划回去客户端账号就 permission denied，兜底静默失效）。
    assert "tool_setting" not in ADMIN_DOMAIN_EXTRA_TABLES
    assert is_admin_domain_table("tool_setting") is False


def test_client_tables_are_not_admin_domain():
    """客户端域表不能被误判成管理域。"""
    for table in (
        "app_user",
        "user_session",
        "agent",
        "conversation",
        "oauth_provider",
        "tool_setting",
    ):
        assert is_admin_domain_table(table) is False


def test_classify_tables_splits_three_domains():
    """分类结果分成管理域、客户端域与未登记三堆。"""
    domains = classify_tables(
        ["admin_user", "app_user", "agent", "brand_new_table", "alembic_version"]
    )
    assert domains.admin == frozenset({"admin_user"})
    assert "app_user" in domains.client
    assert "agent" in domains.client
    assert "alembic_version" in domains.client
    assert domains.unknown == frozenset({"brand_new_table"})


def test_unknown_table_is_reported_for_registration():
    """未登记的表要单独挑出来——新表默认放行，但必须提醒补登记。"""
    domains = classify_tables(["some_new_table"])
    assert domains.unknown == frozenset({"some_new_table"})
    assert domains.admin == frozenset()
    assert domains.client == frozenset()


def test_client_domain_list_is_explicit():
    """客户端域表是显式名单，便于审计。"""
    assert "app_user" in CLIENT_DOMAIN_TABLES
    assert "conversation_owner_event" in CLIENT_DOMAIN_TABLES
    assert "alembic_version" in CLIENT_DOMAIN_TABLES
    # V4.30：工具停用开关在客户端域，但客户端**只读**（写只在管理端）。
    assert "tool_setting" in CLIENT_DOMAIN_TABLES
    assert "tool_setting" in CLIENT_READONLY_TABLES
    # 管理域表绝不能混进客户端域名单。
    assert not (CLIENT_DOMAIN_TABLES & ADMIN_DOMAIN_EXTRA_TABLES)
    assert not any(
        name.startswith(("admin_", "super_admin_")) for name in CLIENT_DOMAIN_TABLES
    )


# --------------------------------------------------------------- 撤权


def test_revoke_is_per_table_and_never_wide():
    """撤权必须逐表来，绝不出现「所有表」这种宽操作。"""
    conn = FakeConnection(tables=["admin_user", "admin_session"], owned=["admin_user"])
    revoked = revoke_role_on_tables(conn, "webagent", {"admin_user", "admin_session"})
    assert revoked == 1
    statements = [s for s in conn.statements if s.startswith("revoke")]
    assert statements == [
        'revoke all privileges on table "public"."admin_user" from "webagent"'
    ]
    assert "all tables" not in " ".join(conn.statements).lower()


def test_revoke_skips_tables_not_owned_by_current_account():
    """PG 撤权要求执行者是 owner，不是 owner 的表一律不动。"""
    conn = FakeConnection(tables=["admin_user"], owned=[])
    assert revoke_role_on_tables(conn, "webagent", {"admin_user"}) == 0
    assert not [s for s in conn.statements if s.startswith("revoke")]


def test_revoke_also_revokes_table_sequences():
    """表上的权限不覆盖序列，自增序列要单独撤。"""
    conn = FakeConnection(
        tables=["admin_user"],
        owned=["admin_user"],
        sequences=["admin_user_id_seq"],
    )
    revoke_role_on_tables(conn, "webagent", {"admin_user"})
    statements = [s for s in conn.statements if s.startswith("revoke")]
    assert (
        'revoke all privileges on sequence "public"."admin_user_id_seq" from "webagent"'
        in statements
    )


def test_role_readable_tables_detects_leak():
    """能读到的表按角色查出来——体检靠它发现残留。"""
    conn = FakeConnection(readable=["admin_user", "app_user"])
    assert role_readable_tables(conn, "webagent") == {"admin_user", "app_user"}


def test_list_table_sequences_inlines_names():
    """序列查询按表名内联，不依赖 expanding 参数。"""
    conn = FakeConnection(tables=["app_user"], sequences=["app_user_id_seq"])
    assert list_table_sequences(conn, ["app_user"]) == {"app_user_id_seq"}
    statement = [s for s in conn.statements if "pg_depend" in s][0]
    # **值**用单引号：双引号会被 PG 当成列名（column "xxx" does not exist）
    assert "'app_user'" in statement
    assert '"app_user"' not in statement


# --------------------------------------------------------------- 授权


def test_grant_is_per_table_with_dml():
    """客户端域表按表授读写，不含 DDL。"""
    conn = FakeConnection(tables=["app_user"], owned=["app_user"])
    assert grant_role_on_tables(conn, "webagent", {"app_user"}) == 1
    statement = [s for s in conn.statements if s.startswith("grant")][0]
    assert (
        'grant SELECT, INSERT, UPDATE, DELETE on table "public"."app_user" '
        'to "webagent"' == statement
    )


def test_grant_keeps_provider_read_only_for_client():
    """客户端只读供应商配置，不给写权限。"""
    conn = FakeConnection(tables=["oauth_provider"], owned=["oauth_provider"])
    grant_role_on_tables(conn, "webagent", {"oauth_provider"})
    statement = [s for s in conn.statements if s.startswith("grant")][0]
    assert (
        'grant SELECT on table "public"."oauth_provider" to "webagent"' == statement
    )


def test_grant_keeps_tool_setting_read_only_for_client():
    """工具停用开关客户端只读：运行期读得到，但改不了（写只走管理端）。"""
    conn = FakeConnection(tables=["tool_setting"], owned=["tool_setting"])
    assert grant_role_on_tables(conn, "webagent", {"tool_setting"}) == 1
    statement = [s for s in conn.statements if s.startswith("grant")][0]
    assert (
        'grant SELECT on table "public"."tool_setting" to "webagent"' == statement
    )


def test_grant_includes_sequences():
    """客户端要往带自增主键的表插数据，序列也得能 nextval。"""
    conn = FakeConnection(
        tables=["app_user"],
        owned=["app_user"],
        sequences=["app_user_id_seq"],
    )
    grant_role_on_tables(conn, "webagent", {"app_user"})
    statements = [s for s in conn.statements if s.startswith("grant")]
    assert (
        'grant usage, select on sequence "public"."app_user_id_seq" to "webagent"'
        in statements
    )


def test_enforce_separation_lets_client_read_tool_setting():
    """tool_setting 不再是管理域表：不撤权、按只读授给客户端（V4.30）。"""
    conn = FakeConnection(
        tables=["tool_setting", "admin_user"],
        owned=["tool_setting", "admin_user"],
        readable=["tool_setting"],
    )
    report = enforce_separation(conn, "webagent")
    revoked_tables = {
        s.split('"')[3]
        for s in conn.statements
        if s.startswith("revoke all privileges on table")
    }
    granted = [s for s in conn.statements if s.startswith("grant") and "on table" in s]
    assert "tool_setting" not in revoked_tables
    assert "admin_user" in revoked_tables
    assert "tool_setting" in report.client_tables
    assert (
        'grant SELECT on table "public"."tool_setting" to "webagent"' in granted
    )
    # 客户端读得到它不算泄漏：泄漏只看管理域表。
    assert report.leaks == frozenset()


# --------------------------------------------------------------- 默认权限


def test_revoke_default_privileges_blocks_future_tables():
    """默认权限要收回，否则下一个迁移建的表会自动带上客户端权限。"""
    conn = FakeConnection()
    assert revoke_default_privileges(conn, "webagent") is True
    statements = [s for s in conn.statements if s.startswith("alter default")]
    assert len(statements) == 2
    assert all('"webagent"' in s for s in statements)


# --------------------------------------------------------------- 端到端


def _separation_conn(**kwargs) -> FakeConnection:
    tables = [
        "admin_user",
        "admin_session",
        "super_admin_account",
        "super_admin_password_reset",
        "casbin_rule",
        "app_user",
        "user_session",
        "oauth_provider",
        "alembic_version",
        "agent",
    ]
    kwargs.setdefault("tables", tables)
    kwargs.setdefault("owned", tables)
    return FakeConnection(**kwargs)


def test_enforce_separation_revokes_admin_domain_only():
    """分离后：管理域表被撤，客户端域表被授。"""
    conn = _separation_conn()
    report = enforce_separation(conn, "webagent")
    revoked_tables = {
        s.split('"')[3]
        for s in conn.statements
        if s.startswith("revoke all privileges on table")
    }
    granted_tables = {
        s.split('"')[3]
        for s in conn.statements
        if s.startswith("grant") and "on table" in s
    }
    assert "super_admin_account" in revoked_tables
    assert "super_admin_password_reset" in revoked_tables
    assert "casbin_rule" in revoked_tables
    assert "app_user" not in revoked_tables
    assert "app_user" in granted_tables
    assert "agent" in granted_tables
    assert report.revoked == 5
    assert report.granted == 5


def test_enforce_separation_reports_leaks_when_client_can_still_read():
    """客户端账号还能读管理域表时，报告里必须出现 leaks。"""
    conn = _separation_conn(readable=["admin_user", "super_admin_account"])
    report = enforce_separation(conn, "webagent")
    assert report.ok is False
    assert "super_admin_account" in report.leaks
    assert "admin_user" in report.leaks


def test_enforce_separation_is_clean_when_no_leak():
    """分离干净时报告是 ok 的。"""
    conn = _separation_conn(readable=["app_user", "agent"])
    report = enforce_separation(conn, "webagent")
    assert report.ok is True
    assert report.leaks == frozenset()


def test_enforce_separation_flags_unregistered_tables():
    """未登记的表按客户端域处理，但要在报告里点出来。"""
    conn = _separation_conn(tables=["admin_user", "app_user", "brand_new"])
    conn._owned = list(conn._tables)
    report = enforce_separation(conn, "webagent")
    assert report.unknown_tables == frozenset({"brand_new"})
    assert "brand_new" in report.client_tables


@pytest.mark.parametrize(
    "table",
    ["admin_user", "admin_session", "super_admin_account", "casbin_rule"],
)
def test_admin_domain_tables_are_never_granted_to_client(table):
    """回归钉死：管理域表永远不会出现在给客户端的授权语句里。"""
    conn = FakeConnection(tables=[table], owned=[table])
    grant_role_on_tables(conn, "webagent", {table})
    assert not [s for s in conn.statements if s.startswith("grant")]


# --------------------------------------------------------------- 静态守卫


def test_client_app_exposes_no_management_endpoints():
    """客户端服务**不提供**任何管理面接口。

    管理面路由（Agent / Workflow / LLM / MCP / Skill / 审计 / 供应商）自
    V4.11 起挂在管理服务上。留在客户端服务里的话，客户端服务就得读后台
    身份表，客户端数据库账号也就没法收回管理域表的权限——两边就不独立了。
    """
    from app.main import create_app

    paths = set(create_app().openapi()["paths"])
    management_prefixes = (
        "/api/agents",
        "/api/skills",
        "/api/workflows",
        "/api/llm-endpoints",
        "/api/mcp",
        "/api/tool-audit",
        "/api/oauth-providers",
        "/api/admin-users",
    )
    assert [p for p in paths if p.startswith(management_prefixes)] == []


def test_client_process_does_not_import_admin_auth_modules():
    """客户端进程 import 时**不得**拉进后台鉴权模块。

    客户端容器一旦 import 了 ``admin_auth`` / ``casbin``，就等于把后台身份的
    读法带进了客户端进程——再加一个管理面路由就会把管理域表的权限要求带回来。
    用**子进程**验证：pytest 进程自己早就 import 过了，看不出来。
    """
    import subprocess
    import sys

    code = (
        "import app.main, sys;"
        "print([m for m in sys.modules"
        " if 'admin_auth' in m or 'admin_authz' in m or 'casbin' in m])"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("[]"), result.stdout


def test_management_endpoints_live_in_admin_service():
    """同一批管理面接口在管理服务上仍然可用（路径不变，向后兼容）。"""
    from services.admin_web.api_app import build_api_app

    paths = set(build_api_app().openapi()["paths"])
    for prefix in ("/api/agents", "/api/skills", "/api/workflows", "/api/mcp"):
        assert any(p.startswith(prefix) for p in paths), prefix
