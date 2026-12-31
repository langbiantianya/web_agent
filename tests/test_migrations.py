"""Alembic 迁移：必须能建出与 ORM 一致的全量表结构。"""

from __future__ import annotations

import ast
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

VERSIONS_DIR = ROOT / "alembic" / "versions"

# MySQL 不允许这几类列带字面量默认值（报错 1101）：
# "BLOB, TEXT, GEOMETRY or JSON column 'xxx' can't have a default value"。
# VARCHAR / INTEGER 等普通类型带默认值是允许的，不在禁列范围内。
MYSQL_NO_DEFAULT_TYPES = {
    "TEXT",
    "UNICODETEXT",
    "LARGEBINARY",
    "JSON",
    "BLOB",
    "LONGTEXT",
    "MEDIUMTEXT",
    "TINYTEXT",
    "LONGBLOB",
    "MEDIUMBLOB",
    "TINYBLOB",
    "JSONB",
    "GEOMETRY",
}

EXPECTED_TABLES = {
    "agent",
    "workflow",
    "conversation",
    "message",
    "run",
    "run_step",
    "run_event",
    "run_approval",
    "run_approval_vote",
    "run_user_input",
    "skill",
    "skill_resource",
    "skill_revision",
    "skill_revision_resource",
    "mcp_server",
    "mcp_tool",
    "llm_endpoint",
    "tool_call_audit",
    "admin_user",
    "admin_audit_event",
    "admin_session",
    "admin_ui_preference",
    "admin_page_definition",
    "admin_component_definition",
    "admin_page_permission",
    "admin_component_permission",
    "authz_policy_version",
    "casbin_rule",
    "oauth_role_mapping",
    "oauth_provider",
    "oauth_login_attempt",
    "super_admin_account",
    "super_admin_session",
    "super_admin_password_reset",
    "app_user",
    "user_identity",
    "user_session",
}


def _run_alembic_upgrade(target: str, db_path: Path) -> subprocess.CompletedProcess:
    """开子进程跑 ``alembic upgrade`` 到指定版本，返回子进程结果。

    必须用子进程：当前进程里已经建好的 engine 会持有 SQLite 连接，
    alembic 再去改同一个库会撞文件锁。
    """
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}"}
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", target],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _alembic_upgrade(db_path: Path) -> None:
    """开子进程跑 ``alembic upgrade head`` 到指定库文件。

    必须用子进程：当前进程里已经建好的 engine 会持有 SQLite 连接，
    alembic 再去改同一个库会撞文件锁。
    """
    result = _run_alembic_upgrade("head", db_path)
    assert result.returncode == 0, result.stderr


def _query(db_path: Path, sql: str) -> list[tuple]:
    """用独立的 sqlite3 连接查迁移产物，绕开 ORM 引擎直接看真实库结构。"""
    # sqlite3 的 `with` 只提交事务、**不关连接**，Windows 上会锁住文件，
    # 必须显式 closing。
    with closing(sqlite3.connect(db_path)) as conn:
        return list(conn.execute(sql))


@pytest.fixture
def migrated_db():
    """跑一次 alembic upgrade head，返回库文件路径。"""
    tmpdir = tempfile.mkdtemp(prefix="webagent_migration_")
    db_path = Path(tmpdir) / "migration_test.db"
    try:
        _alembic_upgrade(db_path)
        yield db_path
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_alembic_creates_all_tables(migrated_db: Path):
    """迁移脚本必须自带完整建表语句，不能依赖「ORM 建过一次」。

    全新库上跑 head 少建一张表，线上首次部署才暴露。
    """
    assert migrated_db.exists()
    names = {r[0] for r in _query(migrated_db, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert EXPECTED_TABLES <= names, f"缺少表：{EXPECTED_TABLES - names}"


def test_alembic_schema_matches_orm(migrated_db: Path):
    """迁移产出的表结构要与 ORM metadata 一致，避免「迁移能跑但字段对不上」。

    连**类型**一起比：只比列名的话，把 BIGINT 主键改成不能自增的类型也能蒙混过关。
    """
    from app.models import Base

    type_map = {table: {c.name: c.type for c in Base.metadata.tables[table].columns}
                for table in EXPECTED_TABLES}

    for table in sorted(EXPECTED_TABLES):
        migrated = {
            r[1]: _sqlite_type(r[2])
            for r in _query(migrated_db, f"PRAGMA table_info({table})")
        }
        expected = {
            name: _sqlite_type(str(t).upper()) for name, t in type_map[table].items()
        }
        assert migrated == expected, (
            f"表 {table} 结构不一致："
            f"迁移={migrated} "
            f"ORM={expected}"
        )


def _sqlite_type(decl: str) -> str:
    """把声明归一化成 SQLite 的可读类型，屏蔽 dialect variant 差异。"""
    d = decl.upper()
    if "VARCHAR" in d or "CHAR" in d:
        return "TEXT"
    if "INT" in d:
        return "INTEGER"
    if "JSON" in d or "TEXT" in d:
        return "TEXT"
    if "DATETIME" in d or "TIMESTAMP" in d or "DATE" in d:
        return "DATETIME"
    if "DECIMAL" in d or "NUMERIC" in d or "FLOAT" in d or "REAL" in d:
        return "REAL"
    return d


def test_primary_keys_are_rowid_aliases(migrated_db: Path):
    """除字符串 UUID 主键的 app_user 外，主键都必须声明成 ``INTEGER PRIMARY KEY``。

    SQLite 里只有 ``INTEGER PRIMARY KEY`` 才是 rowid 别名、才会自增。写成
    ``BIGINT`` 的主键不会自增，插入时必须自己给 id，实际报错是
    "NOT NULL constraint failed: xxx.id"。

    这类问题在 ORM 建表时不会出现：模型用的是
    ``BigInteger().with_variant(Integer, 'sqlite')``（见 :data:`app.models.base.PK`），
    create_all 建出来的就是 INTEGER。**只有走迁移建出来的库**会出问题——而测试
    套件里的库恰恰是 create_all 建的，所以这条断言盯的必须是**迁移产物**。

    上面那条「结构与 ORM 一致」的断言抓不到它：那里的类型归一化把 BIGINT 和
    INTEGER 都算成 "INTEGER"，主键到底能不能自增被抹平了。
    """
    for table in sorted(EXPECTED_TABLES):
        if table in {
            "app_user",
            "admin_page_definition",
            "admin_component_definition",
            "admin_ui_preference",
        }:
            continue
        pk = [
            r for r in _query(migrated_db, f"PRAGMA table_info({table})")
            if r[5]
        ]
        assert len(pk) == 1, f"{table} 的主键列数量是 {len(pk)}，应为 1"
        name, decl = pk[0][1], pk[0][2]
        assert decl.upper() == "INTEGER", (
            f"{table}.{name} 声明成 {decl}——SQLite 上只有 INTEGER PRIMARY KEY "
            f"才自增，写成 BIGINT 会报 NOT NULL constraint failed"
        )
    app_user_pk = [
        r for r in _query(migrated_db, "PRAGMA table_info(app_user)") if r[5]
    ]
    assert len(app_user_pk) == 1
    assert app_user_pk[0][1] == "id"
    assert app_user_pk[0][2].upper() in {"TEXT", "VARCHAR(36)"}


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        ("run_event", {"idx_run_created"}),
        ("message", {"idx_conv", "idx_run"}),
        ("run", {"idx_conv_status", "idx_status"}),
        (
            "conversation",
            # ``idx_user`` 随旧的 ``user_id`` 列一起删除（V4.10 收紧归属）。
            # ``idx_conversation_tenant_owner_updated`` 随 ``tenant_id`` 一起删除（0031 去多租户）。
            # ``idx_conversation_active_run`` 由 0030 新增（审查 M1 原子占位）。
            {"idx_conversation_active_run"},
        ),
        ("user_session", {"idx_user_session_user_active", "idx_user_session_expiry"}),
        ("llm_endpoint", {"idx_llm_endpoint_enabled_priority"}),
        (
            "tool_call_audit",
            {
                "idx_tool_audit_run_created",
                "idx_tool_audit_expires",
            },
        ),
    ],
)
def test_design_indexes_exist(migrated_db: Path, table: str, expected: set[str]):
    """设计文档 §4.2 里那些支撑查询的索引，一个都不能少。"""
    indexes = {r[1] for r in _query(migrated_db, f"PRAGMA index_list({table})")}
    missing = expected - indexes
    assert not missing, f"{table} 缺少索引：{missing}"


#: 迁移 0031 会删掉 ``tenant_id`` 列的表（与迁移里的 ``PREFLIGHT_TABLES`` 一致）。
TENANT_TABLES = (
    "agent",
    "mcp_server",
    "skill",
    "oauth_provider",
    "oauth_login_attempt",
    "conversation",
    "conversation_owner_event",
    "tool_call_audit",
    "app_user",
    "admin_user",
    "admin_audit_event",
    "admin_page_permission",
    "admin_component_permission",
)

#: 随 ``tenant_id`` 一起失效的索引（表名, 索引名）。
TENANT_INDEXES = (
    ("agent", "idx_agent_tenant"),
    ("mcp_server", "idx_mcp_server_tenant_enabled"),
    ("skill", "idx_skill_tenant_status"),
    ("oauth_provider", "idx_oauth_provider_tenant_enabled"),
    ("conversation", "idx_conversation_tenant_owner_updated"),
    ("tool_call_audit", "idx_tool_audit_tenant_created"),
    ("app_user", "idx_app_user_tenant_status"),
    ("admin_user", "idx_admin_user_tenant"),
    ("admin_audit_event", "idx_admin_audit_tenant"),
    ("admin_page_permission", "idx_admin_page_permission_tenant"),
    ("admin_component_permission", "idx_admin_component_permission_tenant"),
)

#: 迁移 0031 的前一个版本——"库还没迁移"时数据库停在这里。
PRE_MIGRATION_REVISION = "c3f7a9b2d4e6"

#: 迁移 0031 自己的版本号。
MIGRATION_0031_REVISION = "d1f0a7c93b52"

#: 当前 head（最后一个迁移）。跑 ``upgrade head`` 之后 alembic_version 停在这里；
#: 每加一个迁移要顺手更新这个常量。
HEAD_REVISION = "f4a2c8d91b07"


def _unique_column_sets(db_path: Path, table: str) -> set[tuple[str, ...]]:
    """取一张表上所有**唯一约束**的列组合。

    SQLite 把唯一约束存成匿名 auto-index（``sqlite_autoindex_<表>_N``），
    名字查不到，但列组合查得到——这正是判断"唯一键是不是只覆盖一列"的依据
    （租户复合唯一 ``(tenant_id, code)`` 与单列唯一 ``(code,)`` 的区别）。
    """
    with closing(sqlite3.connect(db_path)) as conn:
        names = [
            row[1]
            for row in conn.execute(f"PRAGMA index_list({table})")
            if row[3] == "u"  # origin='u'：唯一约束（'c' 普通索引 / 'pk' 主键）
        ]
        sets: set[tuple[str, ...]] = set()
        for name in names:
            # PRAGMA 的参数是标识符而不是值，只能拼——名字来自上面反射出来的
            # 索引列表，不是外部输入。
            pragma = "PRAGMA index_info(" + name + ")"
            rows = conn.execute(pragma).fetchall()
            sets.add(tuple(row[2] for row in rows))
        return sets


def test_tenant_columns_are_gone(migrated_db: Path):
    """迁移 0031 之后，库里不能再有 ``tenant_id`` / ``binding_scope`` 列。

    这两张列留着，模型与库就永远对不上：ORM 写不进去，SQL 又能绕过 ORM 写，
    最后变成"只有某条路径看得见租户"这种查不出来的分叉。
    """
    for table in TENANT_TABLES:
        columns = {r[1] for r in _query(migrated_db, f"PRAGMA table_info({table})")}
        assert "tenant_id" not in columns, f"{table} 还留着 tenant_id 列"
        if table in {"admin_page_permission", "admin_component_permission"}:
            assert "binding_scope" not in columns, f"{table} 还留着 binding_scope 列"


def test_tenant_indexes_are_gone(migrated_db: Path):
    """租户索引必须跟着列一起删掉——索引建在不存在的列上，SQLite 会直接报错。"""
    stale = set()
    for table, index in TENANT_INDEXES:
        indexes = {r[1] for r in _query(migrated_db, f"PRAGMA index_list({table})")}
        if index in indexes:
            stale.add(index)
    assert not stale, f"还留着租户索引：{stale}"


def test_app_user_username_is_globally_unique(migrated_db: Path):
    """``app_user`` 的用户名唯一性不再按租户区分——同库同名必须报冲突。

    唯一约束在 SQLite 里是匿名 auto-index，查不到名字，所以只能验证行为。
    """
    with closing(sqlite3.connect(migrated_db)) as conn:
        conn.execute("INSERT INTO app_user (id, username) VALUES ('u-1', 'dup')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO app_user (id, username) VALUES ('u-2', 'dup')")
        conn.rollback()


# ---------------------------------------------------------------------------
# 迁移 0031 的**数据变换**路径
#
# 上面的断言全是"结构不存在"型，而且跑在空库上——折叠、改名、去重、预检中止
# 一次都没被真正执行过。这里补上带存量数据的用例。
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def pre_migration_db(tmp_path_factory) -> Path:
    """停在 0030 的库——迁移 0031 之前的样子（还有 tenant_id / binding_scope 列）。"""
    db_path = tmp_path_factory.mktemp("pre_migration") / "pre_migration.db"
    result = _run_alembic_upgrade(PRE_MIGRATION_REVISION, db_path)
    assert result.returncode == 0, result.stderr
    return db_path


@pytest.fixture
def pre_migration_copy(tmp_path, pre_migration_db: Path) -> Path:
    """0030 库的一份可写副本——每个用例改自己的那份，互不干扰。"""
    target = tmp_path / "pre_migration_copy.db"
    # 用 sqlite3 的备份 API 而不是 shutil.copy：库可能带着 -wal/-shm 副文件，
    # 直接拷主文件会丢掉 WAL 里还没落盘的数据。
    with closing(sqlite3.connect(pre_migration_db)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
    return target


def _seed_pre_migration_data(db_path: Path) -> None:
    """往 0030 的库里塞进"迁移前"的存量数据。

    覆盖四种情形：

    1. 旧列位的 ``p`` 行（``v0=sub, v1=dom, v2=obj, v3=act``）；
    2. 旧列位的 ``g`` 行（``v0=sub, v1=role, v2=dom``）——角色名在 ``v1``；
    3. 两条**折叠后会变成完全相同**的 ``p`` 行（域名不同、对象与操作相同）；
    4. 一条 ``role_code='tenant_admin'`` 的 ``oauth_role_mapping``。

    id 从 100 起：0029 已经往 ``casbin_rule`` 里补写过内置角色的继承规则
    （id 1..3），这里用一段不重叠的 id，断言时好过滤。
    """
    with closing(sqlite3.connect(db_path)) as conn:
        conn.executescript(
            """
            INSERT INTO casbin_rule (id, ptype, v0, v1, v2, v3, v4, v5) VALUES
                (100, 'p', 'role:tenant_admin', 'tenant:*', 'llm', 'write', NULL, NULL),
                (101, 'g', 'user:u1', 'role:tenant_admin', 'tenant:default', NULL, NULL, NULL),
                (102, 'p', 'role:viewer', 'tenant:a', 'agent', 'read', NULL, NULL),
                (103, 'p', 'role:viewer', 'tenant:b', 'agent', 'read', NULL, NULL);
            INSERT INTO oauth_provider (code, display_name, issuer, client_id)
                VALUES ('idp-1', 'IdP One', 'https://idp.example', 'cid-1');
            INSERT INTO oauth_role_mapping
                (provider_id, claim_name, external_value, role_code)
                SELECT id, 'groups', 'grp-a', 'tenant_admin'
                FROM oauth_provider WHERE code = 'idp-1';
            INSERT INTO admin_page_definition (code, route_key, title)
                VALUES ('page_a', '/page-a', 'Page A');
            INSERT INTO admin_component_definition
                (page_code, code, render_key, kind, label)
                VALUES ('page_a', 'comp_a', 'page_a.comp_a', 'field', 'Field');
            INSERT INTO admin_page_permission
                (tenant_id, binding_scope, page_code, object_name, action_name)
                VALUES (NULL, 'global', 'page_a', 'global-obj', 'read');
            INSERT INTO admin_page_permission
                (tenant_id, binding_scope, page_code, object_name, action_name)
                VALUES ('default', 'tenant:default', 'page_a', 'tenant-obj', 'read');
            INSERT INTO admin_component_permission
                (tenant_id, binding_scope, page_code, component_code, object_name, action_name)
                VALUES (NULL, 'global', 'page_a', 'comp_a', 'global-obj', 'read');
            INSERT INTO admin_component_permission
                (tenant_id, binding_scope, page_code, component_code, object_name, action_name)
                VALUES ('default', 'tenant:default', 'page_a', 'comp_a', 'tenant-obj', 'read');
            INSERT INTO app_user (id, tenant_id, username, status)
                VALUES ('u-1', 'default', 'dup-user', 'active');
            """
        )
        conn.commit()


def test_migration_0031_transforms_existing_data(pre_migration_copy: Path) -> None:
    """带存量数据跑 0031：折叠、改名、去重、版本递增必须真的生效。

    这条是**数据变换**的护栏。最脆弱的是"改名必须排在折叠前面"这条顺序
    约束：``g`` 行的角色名在 ``v1``、``p`` 行在 ``v0``；折叠之后 ``p`` 行的
    ``v1`` 变成了对象名，顺序一反就改错地方——而这种错误在空库上永远看不出来。
    """
    _seed_pre_migration_data(pre_migration_copy)
    version_before = _query(
        pre_migration_copy, "SELECT version FROM authz_policy_version WHERE id = 1"
    )[0][0]
    result = _run_alembic_upgrade("head", pre_migration_copy)
    assert result.returncode == 0, result.stderr

    # p 行折成 (v0=sub, v1=obj, v2=act)；g 行折成 (v0=sub, v1=role)。
    # id=103 与 id=102 折叠后完全相同，去重只留 id 最小的那条。
    # 0033 会给 role:admin 补写两条 casbin 权限（v1='casbin'），这里先排除，
    # 单独在下面断言。
    rules = _query(
        pre_migration_copy,
        "SELECT id, ptype, v0, v1, v2, v3, v4, v5 FROM casbin_rule"
        " WHERE id >= 100 AND v1 <> 'casbin' ORDER BY id",
    )
    assert rules == [
        (100, "p", "role:admin", "llm", "write", None, None, None),
        (101, "g", "user:u1", "role:admin", None, None, None, None),
        (102, "p", "role:viewer", "agent", "read", None, None, None),
    ], "Casbin 的折叠 / 改名 / 去重结果不对"

    # 0033：内置 role:admin 补写 casbin.role_manage / casbin.role_read
    # （存量库原来没有这两条，SSO 的 admin 因此保存不了角色权限）。
    admin_casbin = _query(
        pre_migration_copy,
        "SELECT ptype, v0, v1, v2 FROM casbin_rule"
        " WHERE ptype = 'p' AND v0 = 'role:admin' AND v1 = 'casbin' ORDER BY v2",
    )
    assert admin_casbin == [
        ("p", "role:admin", "casbin", "role_manage"),
        ("p", "role:admin", "casbin", "role_read"),
    ], "0033 没有给 role:admin 补上 casbin 角色管理权限"

    # 0029 补写的内置继承规则里也有 role:tenant_admin，同样要改名。
    inherited = _query(
        pre_migration_copy,
        "SELECT v0, v1 FROM casbin_rule WHERE ptype = 'g' AND v0 = 'role:admin'"
        " ORDER BY v1",
    )
    assert inherited == [
        ("role:admin", "role:operator"),
        ("role:admin", "role:viewer"),
    ], "内置角色继承规则没有跟着改名"

    # OAuth 角色映射改名。
    mappings = _query(pre_migration_copy, "SELECT role_code FROM oauth_role_mapping")
    assert mappings == [("admin",)], "oauth_role_mapping 的角色没改成 admin"

    # 策略版本递增两次：0031 折叠 Casbin 域时 +1；0033 给 role:admin 补写
    # casbin.role_read / casbin.role_manage（存量库里两条都不在）+1。
    versions = _query(
        pre_migration_copy, "SELECT version FROM authz_policy_version WHERE id = 1"
    )
    assert versions == [(version_before + 2,)], "authz_policy_version 没有递增"

    # 租户范围的权限绑定被删掉，全局绑定留下。
    page_bindings = _query(
        pre_migration_copy,
        "SELECT page_code, object_name, action_name FROM admin_page_permission ORDER BY id",
    )
    assert page_bindings == [("page_a", "global-obj", "read")]
    component_bindings = _query(
        pre_migration_copy,
        "SELECT component_code, object_name, action_name"
        " FROM admin_component_permission ORDER BY id",
    )
    assert component_bindings == [("comp_a", "global-obj", "read")]

    # 列与索引都没了。
    for table in TENANT_TABLES:
        columns = {r[1] for r in _query(pre_migration_copy, f"PRAGMA table_info({table})")}
        assert "tenant_id" not in columns, f"{table} 还留着 tenant_id 列"
        if table in {"admin_page_permission", "admin_component_permission"}:
            assert "binding_scope" not in columns, f"{table} 还留着 binding_scope 列"
    stale = set()
    for table, index in TENANT_INDEXES:
        indexes = {
            r[1] for r in _query(pre_migration_copy, f"PRAGMA index_list({table})")
        }
        if index in indexes:
            stale.add(index)
    assert not stale, f"还留着租户索引：{stale}"

    # 新唯一约束真的变成**单列**了。
    assert _unique_column_sets(pre_migration_copy, "app_user") == {
        ("username",),
        ("phone",),
        ("email",),
    }
    assert _unique_column_sets(pre_migration_copy, "skill") == {("code",)}
    assert _unique_column_sets(pre_migration_copy, "oauth_provider") == {("code",)}
    assert _unique_column_sets(pre_migration_copy, "conversation") == {("session_id",)}
    assert _unique_column_sets(pre_migration_copy, "admin_page_permission") == {
        ("page_code", "object_name", "action_name"),
    }
    assert _unique_column_sets(pre_migration_copy, "admin_component_permission") == {
        ("page_code", "component_code", "object_name", "action_name"),
    }

    # 单列唯一约束真的生效。
    with closing(sqlite3.connect(pre_migration_copy)) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO app_user (id, username) VALUES ('u-2', 'dup-user')")
        conn.rollback()


def test_migration_0031_aborts_on_foreign_tenant_and_keeps_columns(
    pre_migration_copy: Path,
) -> None:
    """库里还有非 default 租户数据时，迁移必须中止且**什么都不改**。

    "什么都不改"是关键：MySQL 的 DDL 隐式提交，中途失败会留下改了一半的库。
    这里失败得越早越好——列还在、索引还在、``alembic_version`` 还在 0030，
    人工处理完数据重跑即可。
    """
    with closing(sqlite3.connect(pre_migration_copy)) as conn:
        conn.execute(
            "INSERT INTO agent (code, tenant_id, name, description, system_prompt,"
            " model, base_url, api_key_cipher, temperature, max_tokens, enabled,"
            " version) VALUES ('dirty-a', 'tenant-x', 'a', '', 'x', 'm',"
            " 'http://127.0.0.1:1/v1', 'x', 0.7, 2048, 1, 1)"
        )
        conn.commit()

    result = _run_alembic_upgrade("head", pre_migration_copy)
    assert result.returncode != 0, "脏库竟然升级成功了"
    assert "RuntimeError" in result.stderr, result.stderr
    assert "tenant-x" in result.stderr, result.stderr

    versions = _query(pre_migration_copy, "SELECT version_num FROM alembic_version")
    assert versions == [(PRE_MIGRATION_REVISION,)], "版本号被推进了"
    columns = {r[1] for r in _query(pre_migration_copy, "PRAGMA table_info(agent)")}
    assert "tenant_id" in columns, "中止前就把 tenant_id 删了"
    indexes = {r[1] for r in _query(pre_migration_copy, "PRAGMA index_list(agent)")}
    assert "idx_agent_tenant" in indexes, "中止前就把租户索引删了"


def test_migration_0031_survives_missing_tenant_indexes(pre_migration_copy: Path) -> None:
    """租户索引不在时，迁移照样要能跑完。

    MySQL 的 DDL 是隐式提交的：迁移中途失败会留下"删了一半索引、但
    ``alembic_version`` 还停在 0030"的库。这时候重跑**必须**能继续，否则只能
    人工恢复。索引删除因此要判存在性——同一个函数里，列删除本来就有这层守卫。
    """
    with closing(sqlite3.connect(pre_migration_copy)) as conn:
        for table, index in TENANT_INDEXES:
            conn.execute(f"DROP INDEX {index}")
        conn.commit()

    result = _run_alembic_upgrade("head", pre_migration_copy)
    assert result.returncode == 0, result.stderr
    versions = _query(pre_migration_copy, "SELECT version_num FROM alembic_version")
    assert versions == [(HEAD_REVISION,)]


def test_migration_0031_rerun_does_not_refold_casbin_rows(
    pre_migration_copy: Path,
) -> None:
    """MySQL 半失败后重跑 0031：已折叠的 p 行**不能**再折一次。

    MySQL 的 DDL 隐式提交：0031 先跑 DML（折叠 / 改名 / 去重 / 版本递增），
    再跑第一条 DDL。哪怕第一个 ``drop_index`` 就失败，DML 已经落库，而
    ``alembic_version`` 还停在 0030——运维重跑就会再执行一遍折叠。

    没有未折叠守卫时，第二次折叠会把已经折好的 ``(v1=对象, v2=操作, v3=NULL)``
    再折成 ``(v1=操作, v2=NULL, v3=NULL)``：对象名被操作名覆盖、权限判定随之
    错位，而且退出码是 0（静默损坏）。这里复现的正是这个场景。
    """
    _seed_pre_migration_data(pre_migration_copy)
    first = _run_alembic_upgrade("head", pre_migration_copy)
    assert first.returncode == 0, first.stderr

    def _snapshot() -> list[tuple]:
        """抓一份 casbin_rule 全量快照（含 0029 补写的内置规则）。"""
        return _query(
            pre_migration_copy,
            "SELECT id, ptype, v0, v1, v2, v3, v4, v5 FROM casbin_rule ORDER BY id",
        )

    rules_after_first = _snapshot()
    version_after_first = _query(
        pre_migration_copy, "SELECT version FROM authz_policy_version WHERE id = 1"
    )[0][0]
    unique_tables = (
        "app_user",
        "skill",
        "oauth_provider",
        "conversation",
        "admin_page_permission",
        "admin_component_permission",
    )
    unique_after_first = {
        table: _unique_column_sets(pre_migration_copy, table) for table in unique_tables
    }

    # 模拟「DML 已落库、版本号还没推进」的半失败状态。
    with closing(sqlite3.connect(pre_migration_copy)) as conn:
        conn.execute(
            "UPDATE alembic_version SET version_num = ?",
            (PRE_MIGRATION_REVISION,),
        )
        conn.commit()

    rerun = _run_alembic_upgrade("head", pre_migration_copy)
    assert rerun.returncode == 0, rerun.stderr

    rules_after_rerun = _snapshot()
    assert rules_after_rerun == rules_after_first, (
        "重跑把已经折叠过的 Casbin 行又折叠了一次：" f"{rules_after_rerun}"
    )
    # 显式点名最关键的 p 行：v1 仍是对象名 llm，v2 仍是操作名 write。
    assert (100, "p", "role:admin", "llm", "write", None, None, None) in rules_after_rerun
    assert (101, "g", "user:u1", "role:admin", None, None, None, None) in rules_after_rerun

    # 唯一约束仍是目标列组合，没有重复建 / 被误删。
    for table in unique_tables:
        assert _unique_column_sets(pre_migration_copy, table) == unique_after_first[table], (
            f"重跑后 {table} 的唯一约束列组合变了"
        )

    # 版本号最终停在 head。
    versions = _query(pre_migration_copy, "SELECT version_num FROM alembic_version")
    assert versions == [(HEAD_REVISION,)]

    # authz_policy_version 重跑时会**再递增一次**——这是预期的无害行为：
    # 它只是缓存失效器，多递增一次只会让其它副本多刷新一遍策略。
    version_after_rerun = _query(
        pre_migration_copy, "SELECT version FROM authz_policy_version WHERE id = 1"
    )[0][0]
    assert version_after_rerun == version_after_first + 1


def test_migration_0031_aborts_on_binding_scope_conflict(
    pre_migration_copy: Path,
) -> None:
    """同一权限键同时有 global 与 tenant 两种绑定时，迁移必须中止。

    ``_preflight`` 的第二条 ``RuntimeError`` 分支：折叠成单列唯一约束之后
    这些行会撞键，所以宁可中止也不自动选一个。
    """
    _seed_pre_migration_data(pre_migration_copy)
    with closing(sqlite3.connect(pre_migration_copy)) as conn:
        # 与播种的 global-obj 同键，只是 binding_scope 不同。
        conn.execute(
            "INSERT INTO admin_page_permission"
            " (tenant_id, binding_scope, page_code, object_name, action_name)"
            " VALUES ('default', 'tenant:default', 'page_a', 'global-obj', 'read')"
        )
        conn.commit()

    result = _run_alembic_upgrade("head", pre_migration_copy)
    assert result.returncode != 0, "权限绑定冲突竟然升级成功了"
    assert "RuntimeError" in result.stderr, result.stderr
    assert "global/tenant 冲突" in result.stderr, result.stderr

    versions = _query(pre_migration_copy, "SELECT version_num FROM alembic_version")
    assert versions == [(PRE_MIGRATION_REVISION,)], "版本号被推进了"
    columns = {
        r[1]
        for r in _query(pre_migration_copy, "PRAGMA table_info(admin_page_permission)")
    }
    assert {"tenant_id", "binding_scope"} <= columns, "中止前就把列删了"


@pytest.mark.parametrize(
    ("table", "columns", "values", "extra"),
    [
        (
            "run_event",
            "(run_id, seq, event_type, payload)",
            "(1, 1, 'token', '{}')",
            "(1, 1, 'token', '{}')",
        ),
        (
            "run_step",
            "(run_id, node_id, agent_code, status)",
            "(1, 'n1', 'a', 'pending')",
            "(1, 'n1', 'b', 'pending')",
        ),
    ],
)
def test_unique_constraints_enforced(
    migrated_db: Path, table: str, columns: str, values: str, extra: str
):
    """uk_run_seq / uk_run_node 必须真的生效——回放幂等全靠它们。

    唯一约束在 SQLite 里表现为匿名 auto-index，名字查不到，因此直接验证行为：
    插入重复键必须报错。
    """
    with closing(sqlite3.connect(migrated_db)) as conn:
        conn.execute(f"INSERT INTO {table} {columns} VALUES {values}")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"INSERT INTO {table} {columns} VALUES {extra}")
        conn.rollback()


def _dotted_name(node: ast.AST) -> str | None:
    """把 ``sa.Text`` / ``mysql.LONGTEXT`` 这样的属性链还原成末段名字。

    只取末段（``Text``）就够了：判定禁列只看类型本身，不看它挂在哪个命名空间下。
    """
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _column_type_name(node: ast.AST) -> str | None:
    """取列的类型名，剥掉 ``with_variant`` 这层方言包装。

    ``sa.Text().with_variant(mysql.LONGTEXT(), "mysql")`` 的类型仍然是 Text 系，
    一样不能让 MySQL 接受默认值，所以必须往里剥。
    """
    if isinstance(node, ast.Call):
        func = node.func
        # sa.Text() / mysql.LONGTEXT()
        if isinstance(func, ast.Attribute):
            if func.attr == "with_variant" and func.value is not None:
                return _column_type_name(func.value)
            return func.attr
        # 直接传类型类：sa.Text
        return _dotted_name(func)
    # 直接传类型：sa.Text
    return _dotted_name(node)


def test_no_text_or_json_column_has_server_default():
    """迁移里禁止出现「TEXT/JSON/BLOB 类列带字面量默认值」。

    MySQL 会直接拒绝这种 DDL：

    ``(1101, "BLOB, TEXT, GEOMETRY or JSON column 'prompt' can't have a
    default value")``

    这个坑在本地测不出来——SQLite 和 PostgreSQL 都接受 TEXT 默认值，测试套件
    用的又是 SQLite，所以它只在真 MySQL 部署时才炸，而且炸在建表阶段，容器
    陷入 CrashLoop。开发期唯一挡得住它的办法就是静态扫迁移脚本。

    带默认值本身不是错（VARCHAR/INTEGER 列完全合法，比如 status 的
    ``server_default="pending"``），只有 MySQL 禁列类型才是问题，所以按类型判。
    """
    offenders: list[str] = []
    for py_file in sorted(VERSIONS_DIR.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (isinstance(func, ast.Attribute) and func.attr == "Column"):
                continue
            # sa.Column(name, type, ...) —— 类型是第 2 个位置参数
            if len(node.args) < 2:
                continue
            type_name = _column_type_name(node.args[1])
            if type_name is None or type_name.upper() not in MYSQL_NO_DEFAULT_TYPES:
                continue
            has_default = any(kw.arg == "server_default" for kw in node.keywords)
            if has_default:
                column = node.args[0]
                col_name = (
                    column.value if isinstance(column, ast.Constant) else "<动态列名>"
                )
                offenders.append(f"{py_file.name}:{node.lineno} 列 {col_name} ({type_name})")

    assert not offenders, (
        "MySQL 不允许 TEXT/JSON/BLOB 列带默认值（1101），请去掉这些列的 "
        "server_default，改用 ORM 的 Python 侧 default：\n  " + "\n  ".join(offenders)
    )


# 只用来确定方言，**不建立任何连接**：alembic 的离线模式（``--sql``）只渲染
# DDL，不连库，所以这里不需要真的 MySQL。
MYSQL_DIALECT_URL = "mysql+asyncmy://render:render@127.0.0.1:3306/render_only"

# MySQL 拒绝的「函数默认值没括号」：DEFAULT now() 是非法的，
# 只有 DEFAULT (now()) 才是合法的表达式默认值（MySQL 8.0.13+）。
BARE_FUNC_DEFAULT_RE = re.compile(r"DEFAULT\s+(?!\()[A-Za-z_]+\s*\(")

# 列定义行里出现「文本/二进制/JSON 类型 + DEFAULT」就是 1101。
# 渲染出来的 DDL 每个列定义占一行，所以按行匹配即可（``[^\n]*`` 不跨行）。
TEXT_TYPE_DEFAULT_RE = re.compile(
    r"^\s*\w+\s+(?:TINY|MEDIUM|LONG)?(?:TEXT|BLOB)\b[^\n]*\bDEFAULT\b",
    re.MULTILINE | re.IGNORECASE,
)
JSON_TYPE_DEFAULT_RE = re.compile(
    r"^\s*\w+\s+(?:JSON|JSONB)\b[^\n]*\bDEFAULT\b",
    re.MULTILINE | re.IGNORECASE,
)


def _render_mysql_ddl() -> str:
    """离线渲染「升级到 head」的完整 MySQL DDL。

    用 alembic 的 ``--sql``（离线）模式：不连数据库，只把每个迁移会发出的
    SQL 打出来。这样就能在**没有 MySQL 的机器上**检查「发给 MySQL 的 DDL 是否
    会被服务端拒绝」——这正是本地测试唯一缺的那一环。
    """
    env = {**os.environ, "DATABASE_URL": MYSQL_DIALECT_URL}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_mysql_ddl_uses_only_defaults_mysql_accepts():
    """渲染出来的 MySQL DDL 里不能有服务端会拒绝的默认值写法。

    一条硬规则，是真 MySQL 上撞出来的：

    **TEXT/BLOB/JSON 列不能带默认值**——服务端报 1101
    "BLOB, TEXT, GEOMETRY or JSON column 'xxx' can't have a default value"。

    这类错误在本地测不出来——SQLite 和 PostgreSQL 都接受 TEXT 默认值，测试
    套件用的又是 SQLite，所以它只在真 MySQL 部署时才炸，而且炸在建表阶段，
    容器陷入 CrashLoop。

    （函数默认值必须带括号那条由下面那条更精确的测试负责。）
    """
    ddl = _render_mysql_ddl()
    assert ddl.strip(), "离线渲染出来的 DDL 是空的，说明 alembic 离线模式没跑起来"

    problems = [
        f"TEXT/BLOB 列带默认值：{m.group(0).strip()}"
        for m in TEXT_TYPE_DEFAULT_RE.finditer(ddl)
    ]
    problems += [
        f"JSON 列带默认值：{m.group(0).strip()}"
        for m in JSON_TYPE_DEFAULT_RE.finditer(ddl)
    ]

    assert not problems, (
        "渲染出的 MySQL DDL 里有服务端会拒绝的默认值写法（1101）：\n  "
        + "\n  ".join(problems)
    )


def test_mysql_ddl_keeps_function_defaults_parenthesized():
    """函数默认值在 DDL 里必须带括号——逐个点名检查，别只靠正则。

    这是上一条测试的**精确版**：只认 ``DEFAULT (now())`` 这种带括号的写法，
    其余的函数默认值（``now()`` / ``current_timestamp()`` / ``uuid()`` …）
    一律算违规。MySQL 8.0.13 之后才支持表达式默认值，且语法要求带括号。
    """
    ddl = _render_mysql_ddl()
    offenders = [
        line.strip()
        for line in ddl.splitlines()
        if BARE_FUNC_DEFAULT_RE.search(line)
    ]
    assert not offenders, (
        "MySQL 的表达式默认值必须带括号（DEFAULT (now()) 合法，DEFAULT now() "
        "报 1067）：\n  " + "\n  ".join(offenders)
    )
