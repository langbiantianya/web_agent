"""客户端账号与管理账号的权限域分离（V4.11）。

## 为什么是「同库、两账号、分离权限域」

生产部署是**一个 PostgreSQL 库、两个账号**：

- ``DATABASE_URL`` —— 客户端账号（PG 里是 ``webagent``）
- ``ADMIN_DATABASE_URL`` —— 管理账号（PG 里是 ``webagent_admin``）

**不能分库**：管理端要管理客户端的资源（Agent / Workflow / LLM 端点 /
MCP / 会话），分库等于管理界面写进去的东西客户端读不到。

**能分的是权限域**：客户端账号**不该**看见管理面的数据，尤其是

- ``super_admin_account`` —— 超级管理员的口令摘要；
- ``super_admin_password_reset`` —— 待生效的新口令；
- ``admin_user`` / ``admin_session`` / ``casbin_rule`` —— 后台身份与授权。

早先的部署文档给客户端账号授的是「库内所有表」：

.. code-block:: sql

    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO webagent;

于是客户端账号也能读管理面的表——这条边界正是本模块要收回的。

## 表的三个归属

============================  ==========================================
域                            含义
============================  ==========================================
**管理域**（admin domain）    只有管理账号能碰；客户端账号**零权限**。
**客户端域**（client domain）  客户端运行期要读写；管理账号当然也有权限。
**未登记**（unknown）          新迁移建出来的表，既不在名单里也不匹配前缀
                              规则。按客户端域处理（否则客户端立刻
                              permission denied），但会**告警**，要求把表
                              登记进名单。
============================  ==========================================

管理域的判定用**前缀规则 + 显式名单**：``admin_`` / ``super_admin_`` 前缀
覆盖后台身份、会话、审计、页面与组件定义；``casbin_rule`` /
``oauth_role_mapping`` / ``authz_policy_version`` 是授权表，没有前缀，
单独列出来。

客户端域里有两张表客户端**只读**（``CLIENT_READONLY_TABLES``）：
``oauth_provider``（登录要读供应商配置）与 ``tool_setting``（运行期要读工具
停用开关，V4.30）。两张表都只由管理端写；``tool_setting`` 里只有工具名与
开关，没有任何敏感内容，放在客户端域不会削弱管理域边界。

## 为什么要「按表精确操作」

PG 的权限是**按表**给的，``GRANT ... ON ALL TABLES`` 这种宽授权正是问题
本身；把「我拥有的所有表」授给客户端账号，等于把口令摘要交出去。所以这里
只做两件事：

1. **撤销**：客户端账号在管理域表上的**全部**权限（含序列）；
2. **授予**：客户端账号在客户端域表上的读写权限（含序列）。

外加一条**防复发**：``ALTER DEFAULT PRIVILEGES ... REVOKE``，让管理账号
以后新建的表**不再自动**带上客户端账号的权限——否则下一次迁移就会把新表
悄悄放回共享状态。

## 为什么用管理账号去撤客户端账号的权限

PG 的 ``REVOKE`` 要求执行者是**表的 owner**（或持有 grant option）。
管理账号拥有管理域表，所以撤得掉；而客户端账号在管理域表上的权限正是
早先被宽授权授出去的——由 owner 收回，天经地义。反过来（客户端账号去撤
管理账号的权限）不成立，也不需要。

本模块**不碰**表 owner：``ALTER TABLE ... OWNER TO`` 需要超级管理员或角色
成员关系，那是 DBA 的一次性操作，不该由应用账号自己做。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import text

logger = logging.getLogger(__name__)

#: 管理域表的前缀规则。命中即视为「只有管理账号能碰」。
ADMIN_TABLE_PREFIXES: tuple[str, ...] = ("admin_", "super_admin_")

#: 管理域表里没有前缀规则的（授权表）。
ADMIN_DOMAIN_EXTRA_TABLES: frozenset[str] = frozenset(
    {
        "casbin_rule",
        "oauth_role_mapping",
        "authz_policy_version",
    }
)

#: 客户端域表（显式登记，便于审计）。
CLIENT_DOMAIN_TABLES: frozenset[str] = frozenset(
    {
        "alembic_version",
        "agent",
        "app_user",
        "conversation",
        "conversation_owner_event",
        "llm_endpoint",
        "mcp_server",
        "mcp_tool",
        "message",
        "oauth_login_attempt",
        "oauth_provider",
        "run",
        "run_approval",
        "run_approval_vote",
        "run_event",
        "run_step",
        # V4.33：用户交互节点（interact）的待答与回答。客户端运行期要读写它。
        "run_user_input",
        "skill",
        "skill_resource",
        "skill_revision",
        "skill_revision_resource",
        "tool_call_audit",
        # V4.30：工具配置页的「智能体可用」开关。只有工具名与开关、没有敏感
        # 内容；运行期 ``app.core.tools._disabled_tool_names`` 必须读得到它，
        # 否则「停用工具」的运行期兜底每次都会 permission denied 后失效。
        # 客户端**只读**，见 ``CLIENT_READONLY_TABLES``。
        "tool_setting",
        "user_identity",
        "user_session",
        "workflow",
    }
)

#: 客户端只读即可的表：登录要读 provider 配置（``oauth_provider``），运行期
#: 要读工具停用开关（``tool_setting``，V4.30）——都只由管理端写。
CLIENT_READONLY_TABLES: frozenset[str] = frozenset(
    {"oauth_provider", "tool_setting"}
)

#: 授给客户端账号的权限集合：读 + 写 + 删。不含 DDL。
CLIENT_ROLE_PRIVILEGES: tuple[str, ...] = ("SELECT", "INSERT", "UPDATE", "DELETE")


@dataclass(frozen=True)
class TableDomains:
    """一次表分类的结果。"""

    admin: frozenset[str] = frozenset()
    client: frozenset[str] = frozenset()
    unknown: frozenset[str] = frozenset()

    @property
    def all_tables(self) -> frozenset[str]:
        """分类涉及的全部表。"""
        return self.admin | self.client | self.unknown


def is_admin_domain_table(table: str) -> bool:
    """判断一张表是否属于管理域。"""
    name = table.strip().lower()
    if name in ADMIN_DOMAIN_EXTRA_TABLES:
        return True
    return any(name.startswith(prefix) for prefix in ADMIN_TABLE_PREFIXES)


def classify_tables(tables: Iterable[str]) -> TableDomains:
    """把表名分成管理域、客户端域与未登记三堆。

    未登记的表按**客户端域**处理（客户端要能访问新表），但单独挑出来，
    便于告警并要求补登记。
    """
    admin: set[str] = set()
    client: set[str] = set()
    unknown: set[str] = set()
    for raw in tables:
        name = raw.strip()
        if not name:
            continue
        lowered = name.lower()
        if is_admin_domain_table(lowered):
            admin.add(name)
        elif lowered in CLIENT_DOMAIN_TABLES:
            client.add(name)
        else:
            unknown.add(name)
    return TableDomains(
        admin=frozenset(admin),
        client=frozenset(client),
        unknown=frozenset(unknown),
    )


def _quote_ident(name: str) -> str:
    """把标识符安全地引起来（PG 的双引号）。"""
    return '"' + name.replace('"', '""') + '"'


def _quote_role(role: str) -> str:
    """把角色名安全地引起来（PG 的双引号）。"""
    return '"' + role.replace('"', '""') + '"'


def _quote_literal(value: str) -> str:
    """把**值**安全地引起来（PG 的单引号）。

    标识符（表名、列名）用双引号，**值**用单引号——两者不能混。序列查询里
    的 ``t.relname in (...)`` 装的是值，写成双引号会被 PG 当成列名，报
    ``column "xxx" does not exist``。
    """
    return "'" + value.replace("'", "''") + "'"


def _sql(template: str, **kwargs: str) -> str:
    """把 SQL 模板填好参数。

    单独抽一层是为了让「参数只来自引号过的标识符」这件事在代码里看得见：
    表名、角色名都走 :func:`_quote_ident` / :func:`_quote_role`，不拼裸串。
    """
    return template.format(**kwargs)


def list_public_tables(bind) -> set[str]:
    """列出 public schema 里的普通表。"""
    dialect = bind.dialect.name
    if dialect == "postgresql":
        rows = bind.execute(
            text(
                "select table_name from information_schema.tables "
                "where table_schema = 'public' and table_type = 'BASE TABLE'"
            )
        ).fetchall()
        return {str(row[0]) for row in rows}
    if dialect == "mysql":
        rows = bind.execute(
            text(
                "select table_name from information_schema.tables "
                "where table_schema = database() and table_type = 'BASE TABLE'"
            )
        ).fetchall()
        return {str(row[0]) for row in rows}
    return set()


def list_owned_tables(bind) -> set[str]:
    """列出**当前账号自己拥有**的表（PG 的授权要求 owner）。"""
    dialect = bind.dialect.name
    if dialect == "postgresql":
        rows = bind.execute(
            text(
                "select c.relname from pg_class c "
                "join pg_namespace n on n.oid = c.relnamespace "
                "where n.nspname = 'public' and c.relkind = 'r' "
                "and pg_get_userbyid(c.relowner) = current_user"
            )
        ).fetchall()
        return {str(row[0]) for row in rows}
    if dialect == "mysql":
        rows = bind.execute(
            text(
                "select table_name from information_schema.tables "
                "where table_schema = database() and table_type = 'BASE TABLE'"
            )
        ).fetchall()
        return {str(row[0]) for row in rows}
    return set()


def list_table_sequences(bind, tables: Iterable[str]) -> set[str]:
    """列出属于这些表的序列（serial / identity 列的自增序列）。

    表上的权限**不覆盖**序列：客户端要往带自增主键的表插数据，就得单独
    拿到序列的 USAGE。只授表不授序列的现象是「查得到、插不进」。
    """
    names = sorted({name for name in tables if name})
    if not names:
        return set()
    dialect = bind.dialect.name
    if dialect != "postgresql":
        return set()
    quoted = ", ".join(_quote_literal(name) for name in names)
    rows = bind.execute(
        text(
            "select c.relname from pg_class c "
            "join pg_namespace n on n.oid = c.relnamespace "
            "join pg_depend d on d.objid = c.oid and d.classid = 'pg_class'::regclass "
            "and d.deptype in ('a', 'i') "
            "join pg_class t on t.oid = d.refobjid "
            "where n.nspname = 'public' and c.relkind = 'S' "
            "and t.relname in (" + quoted + ")"
        ),
    ).fetchall()
    return {str(row[0]) for row in rows}


def role_readable_tables(bind, role: str) -> set[str]:
    """列出客户端账号**实际能读**的表（有效权限，含 PUBLIC 与角色继承）。

    这是「体检」用的：改完权限后再查一遍，如果管理域表还在里面，说明
    分离没做干净。
    """
    dialect = bind.dialect.name
    if dialect == "postgresql":
        rows = bind.execute(
            text(
                "select c.relname from pg_class c "
                "join pg_namespace n on n.oid = c.relnamespace "
                "join pg_roles r on r.rolname = :role "
                "where n.nspname = 'public' and c.relkind in ('r', 'p') "
                "and pg_catalog.has_table_privilege(r.oid, c.oid, 'SELECT')"
            ).bindparams(role=role),
        ).fetchall()
        return {str(row[0]) for row in rows}
    if dialect == "mysql":
        rows = bind.execute(
            text(
                "select table_name from information_schema.schema_table_privileges "
                "where table_schema = database() and grantee in (:grantee) "
                "and privilege_type = 'SELECT'"
            ).bindparams(grantee=role),
        ).fetchall()
        return {str(row[0]) for row in rows}
    return set()


def revoke_role_on_tables(
    bind,
    role: str,
    tables: Iterable[str],
    *,
    include_sequences: bool = True,
) -> int:
    """撤销角色在指定表上的**全部**权限。

    只处理当前账号**拥有**的表：PG 的 ``REVOKE`` 要求执行者是 owner。

    Returns:
        实际撤销的表数量。
    """
    dialect = bind.dialect.name
    owned = list_owned_tables(bind)
    targets = sorted({name for name in tables if name in owned})
    if not targets:
        return 0
    if dialect == "postgresql":
        for table in targets:
            bind.execute(
                text(_sql("revoke all privileges on table {schema}.{table} from {role}", 
                    schema=_quote_ident("public"),
                    table=_quote_ident(table),
                    role=_quote_role(role),
                ))
            )
        if include_sequences:
            for sequence in sorted(list_table_sequences(bind, targets)):
                bind.execute(
                    text(_sql("revoke all privileges on sequence {schema}.{seq} from {role}", 
                        schema=_quote_ident("public"),
                        seq=_quote_ident(sequence),
                        role=_quote_role(role),
                    ))
                )
        logger.info(
            "已撤销账号 %s 在 %s 张管理域表上的权限", role, len(targets)
        )
        return len(targets)
    if dialect == "mysql":
        database = bind.engine.url.database or ""
        for table in targets:
            bind.execute(
                text(_sql("revoke all privileges on `{database}`.`{table}` from '{role}'@'%'", database=database, table=table, role=role))
            )
        logger.info("已撤销账号 %s 在 %s 张表上的权限", role, len(targets))
        return len(targets)
    # SQLite 单用户，没有账号隔离这回事。
    return 0


def grant_role_on_tables(
    bind,
    role: str,
    tables: Iterable[str] | None,
    *,
    privileges: Iterable[str] = CLIENT_ROLE_PRIVILEGES,
    include_sequences: bool = True,
) -> int:
    """给角色授予指定表上的读写权限。

    只处理当前账号**拥有**的表（PG 的 ``GRANT`` 要求授权者是 owner）。
    只读表按 ``CLIENT_READONLY_TABLES`` 自动收敛成 ``SELECT``。

    **管理域表一律拒绝授权**——哪怕调用方点名要。这是防呆：授权是本模块
    里唯一会把权限**给出去**的操作，管理域表在这里就该是死路。

    ``tables`` 传 ``None`` 表示「当前账号拥有的所有表」（排除管理域表）。

    Returns:
        实际授权的表数量。
    """
    dialect = bind.dialect.name
    owned = list_owned_tables(bind)
    if tables is None:
        candidates = owned
    else:
        candidates = {name for name in tables if name in owned}
    targets = sorted(
        name for name in candidates if not is_admin_domain_table(name)
    )
    if not targets:
        return 0
    if dialect == "postgresql":
        for table in targets:
            allowed = (
                ("SELECT",)
                if table.lower() in CLIENT_READONLY_TABLES
                else tuple(privileges)
            )
            bind.execute(
                text(_sql("grant {privileges} on table {schema}.{table} to {role}", 
                    privileges=", ".join(allowed),
                    schema=_quote_ident("public"),
                    table=_quote_ident(table),
                    role=_quote_role(role),
                ))
            )
        if include_sequences:
            for sequence in sorted(list_table_sequences(bind, targets)):
                bind.execute(
                    text(_sql("grant usage, select on sequence {schema}.{seq} to {role}", 
                        schema=_quote_ident("public"),
                        seq=_quote_ident(sequence),
                        role=_quote_role(role),
                    ))
                )
        logger.info("已把 %s 张表的权限授予账号 %s", len(targets), role)
        return len(targets)
    if dialect == "mysql":
        database = bind.engine.url.database or ""
        for table in targets:
            allowed = (
                "SELECT"
                if table.lower() in CLIENT_READONLY_TABLES
                else ",".join(privileges)
            )
            bind.execute(
                text(_sql("grant {privileges} on `{database}`.`{table}` to '{role}'@'%'", 
                    privileges=allowed,
                    database=database,
                    table=table,
                    role=role,
                ))
            )
        logger.info("已把 %s 张表的权限授予账号 %s", len(targets), role)
        return len(targets)
    return 0


def _mysql_database_grantees(bind, role: str) -> list[str]:
    """列出角色在**当前库**上持有库级授权的实际账号（含 host）。

    ``information_schema.schema_privileges.grantee`` 形如 ``'webagent'@'%'``；
    同一个用户名可能因不同 host 有多条（``'webagent'@'localhost'``、
    ``'webagent'@'%'``），撤销时要逐条撤干净，不能只猜一个 host。
    """
    rows = bind.execute(
        text(
            "select distinct grantee from information_schema.schema_privileges "
            "where table_schema = database()"
        )
    ).fetchall()
    prefix = f"'{role}'@"
    return sorted(
        {str(row[0]) for row in rows if str(row[0]).startswith(prefix)}
    )


def mysql_database_grant_exists(bind, role: str) -> bool:
    """判断角色在**当前库**上有没有库级授权（MySQL 专用）。

    库级授权（``GRANT ... ON `db`.*``）是 MySQL 上最危险的一种授权：它把
    整个库交出去，连管理域表（超管口令摘要）一起。

    Returns:
        是否有库级授权。非 MySQL 方言一律返回 ``False``。
    """
    dialect = bind.dialect.name
    if dialect != "mysql":
        return False
    return bool(_mysql_database_grantees(bind, role))


def revoke_role_on_database(bind, role: str) -> bool:
    """撤销角色在**当前库**上的库级授权（MySQL 专用）。

    ## 为什么必须有这个入口

    MySQL 的权限是各层级**并集**，而 ``REVOKE`` 只能在**同一层级**上撤销：
    库级 ``GRANT`` 给的权限，逐表 ``REVOKE`` 撤不掉。所以「曾经整库授权过」
    的部署，光靠逐表撤销与逐表授权，分离是收不干净的——客户端账号照样能读
    管理域表。

    PG 没有这个问题（权限只按表给），因此这个入口只对 MySQL 生效。

    **防复发**：MySQL 没有 PG 的 ``ALTER DEFAULT PRIVILEGES`` 等价物，新建的表
    不会自动带上别人的权限——真正的防复发是「不授库级」。本函数负责把**已经
    授出去的**库级授权收回来（按 ``schema_privileges`` 里实际的 grantee 逐条
    撤销，覆盖不同 host 的账号）。

    Returns:
        是否成功撤销（无库级授权或非 MySQL 方言返回 ``False``）。
    """
    dialect = bind.dialect.name
    if dialect != "mysql":
        return False
    grantees = _mysql_database_grantees(bind, role)
    if not grantees:
        return False
    database = bind.engine.url.database or ""
    # grantee 来自 information_schema（``'user'@'host'``）；校验形状后再拼进
    # REVOKE 语句——MySQL 的账号名不能走绑定参数。
    valid_grantees = [
        grantee for grantee in grantees if re.match(r"^'.+'@'.+'$", grantee)
    ]
    if not valid_grantees:
        return False
    revoked = False
    for grantee in valid_grantees:
        try:
            bind.execute(
                text(_sql(
                    "revoke all privileges on `{database}`.* from {grantee}",
                    database=database,
                    grantee=grantee,
                ))
            )
            revoked = True
        except Exception:  # noqa: BLE001 - 撤不掉要记下来，不能让分离静默「成功」
            logger.exception(
                "撤销账号 %s 在库 %s 上的库级授权失败", grantee, database
            )
    if revoked:
        logger.info("已撤销账号 %s 在库 %s 上的库级授权", role, database)
    return revoked


def revoke_default_privileges(bind, role: str) -> bool:
    """收回「以后新建的表自动带上该账号权限」这条默认授权。

    PG 的默认权限只影响**执行账号自己新建**的对象——管理账号跑迁移建的表
    属于这一类。不收回的话，下一次迁移新建的管理表会自动带上客户端账号的
    权限，分离立刻破功。

    **MySQL 没有等价物**（没有 ``ALTER DEFAULT PRIVILEGES``）：新建的表不会
    自动带上别人的权限，所以那里不需要这一步。MySQL 上的防复发靠的是
    「不授库级」——见 :func:`revoke_role_on_database` 收回历史遗留的整库授权。

    Returns:
        是否成功执行（不支持的方言返回 ``False``）。
    """
    dialect = bind.dialect.name
    if dialect != "postgresql":
        if dialect == "mysql":
            logger.info(
                "MySQL 没有默认权限机制，防复发靠「不授库级」；"
                "历史遗留的库级授权由 revoke_role_on_database 收回"
            )
        return False
    bind.execute(
        text(_sql("alter default privileges in schema public "
            "revoke all on tables from {role}", role=_quote_role(role)))
    )
    bind.execute(
        text(_sql("alter default privileges in schema public "
            "revoke all on sequences from {role}", role=_quote_role(role)))
    )
    logger.info("已收回账号 %s 在 public 上的默认权限", role)
    return True


@dataclass
class SeparationReport:
    """一次分离的结果，用于打印与断言。"""

    admin_tables: frozenset[str] = field(default_factory=frozenset)
    client_tables: frozenset[str] = field(default_factory=frozenset)
    unknown_tables: frozenset[str] = field(default_factory=frozenset)
    revoked: int = 0
    granted: int = 0
    #: MySQL：是否撤掉了历史遗留的**库级**授权（逐表 REVOKE 撤不掉它）。
    database_grant_revoked: bool = False
    leaks: frozenset[str] = field(default_factory=frozenset)

    @property
    def ok(self) -> bool:
        """分离是否彻底（管理域表没有残留可读权限）。"""
        return not self.leaks


def enforce_separation(bind, client_role: str) -> SeparationReport:
    """在**管理账号**的连接上执行一次完整的权限域分离。

    流程：

    1. 列出库里的表并分类（管理域 / 客户端域 / 未登记）；
    2. 撤销客户端账号在管理域表上的全部权限（含序列）；
    3. 授予客户端账号在客户端域表上的读写权限（含序列）；
    4. 收回默认权限，防止下一次迁移把新表放回共享状态；
    5. 复查客户端账号还能读哪些表，把残留列成 **leaks**。

    Args:
        bind: **管理账号**的连接（要能改权限，通常是表 owner）。
        client_role: 客户端账号名。

    Returns:
        分离报告；``report.leaks`` 非空说明分离没做干净。
    """
    existing = list_public_tables(bind)
    domains = classify_tables(existing)
    if domains.unknown:
        logger.warning(
            "以下表不在客户端域名单里，按客户端域处理；请补登记到 "
            "app/core/db_separation.py 的 CLIENT_DOMAIN_TABLES：%s",
            "、".join(sorted(domains.unknown)),
        )

    report = SeparationReport(
        admin_tables=domains.admin,
        client_tables=domains.client | domains.unknown,
        unknown_tables=domains.unknown,
    )
    report.revoked = revoke_role_on_tables(bind, client_role, domains.admin)
    report.granted = grant_role_on_tables(bind, client_role, report.client_tables)
    # MySQL：整库授权要单独撤——库级 GRANT 的权限逐表 REVOKE 撤不掉。
    # 放在逐表授权**之后**：万一撤失败，客户端账号至少还留着该有的表级权限，
    # 不会从「权限过大」变成「完全不可用」。
    report.database_grant_revoked = revoke_role_on_database(bind, client_role)
    revoke_default_privileges(bind, client_role)

    readable = role_readable_tables(bind, client_role)
    report.leaks = frozenset(
        table for table in domains.admin if table in readable
    )
    if report.leaks:
        logger.error(
            "客户端账号 %s 仍可读管理域表：%s",
            client_role,
            "、".join(sorted(report.leaks)),
        )
    return report


__all__ = [
    "ADMIN_DOMAIN_EXTRA_TABLES",
    "ADMIN_TABLE_PREFIXES",
    "CLIENT_DOMAIN_TABLES",
    "CLIENT_READONLY_TABLES",
    "CLIENT_ROLE_PRIVILEGES",
    "SeparationReport",
    "TableDomains",
    "classify_tables",
    "enforce_separation",
    "grant_role_on_tables",
    "is_admin_domain_table",
    "list_owned_tables",
    "list_public_tables",
    "list_table_sequences",
    "mysql_database_grant_exists",
    "revoke_default_privileges",
    "revoke_role_on_database",
    "revoke_role_on_tables",
    "role_readable_tables",
]





