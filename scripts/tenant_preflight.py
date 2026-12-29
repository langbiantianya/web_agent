"""删除多租户前的只读预检：任何非 default 租户数据都中止迁移。

用法::

    python -m scripts.tenant_preflight [--allow-missing]

**只读保证**：本脚本只发 SELECT 与元数据查询，不建表、不写数据、不改结构，
因此可以在生产库副本上安全运行。

退出码：

- ``0``——预检通过：库里没有多租户数据，且该查的都查到了；
- ``1``——发现多租户数据/权限绑定冲突，或**有目标根本没查到**；
- ``2``——预检本身跑不起来（缺驱动、import 失败、客户端库连不上等）。

**两个库、两个账号**：生产部署是**一个库、两个账号**（见
``app/core/db_separation.py`` 与 ``deploy/README.md``）——客户端账号
（``DATABASE_URL``）只对客户端域表有权限，管理账号（``ADMIN_DATABASE_URL``）
才有管理域表的权限。所以本脚本**两个库都要扫**：

- 客户端域表（``agent`` / ``oauth_provider`` …）→ 客户端库会话；
- 管理域表（``admin_*`` / ``casbin_rule`` / ``oauth_role_mapping`` …）→ 管理库会话。

管理域表的判定直接用 :func:`app.core.db_separation.is_admin_domain_table`，
不自己另写一套前缀规则。管理库会话走 ``services.admin_web.db.AdminSessionLocal``：
``ADMIN_DATABASE_URL`` 没配时它回落到主库地址（本地开发仍是同一个库），
配了就连管理账号所在的库。

**两个库的处理不对称**（下游 Task 3 / Task 4 会直接调用 :func:`collect_report`）：

- **客户端库不可达** → 直接抛异常（没有客户端库就谈不上"客户端域干净"）；
- **管理库不可达** → 不抛，记 ``db_unreachable`` 状态并判为不安全。

**"列已被迁移删掉" ≠ "没查到"**：迁移 0031 落地后，``tenant_id`` 与
``binding_scope`` 这些租户相关列就不存在了。这是**好消息**（说明迁移已经生效、
库已经是单租户），记 ``already_migrated``，**不进缺失清单、不阻塞**。
只有三种"没查到"默认阻塞：``table_missing``（表整个不存在）、
``no_permission``（看得见表但没有读权限）、``db_unreachable``（库连不上）。
``--allow-missing`` 只放宽这三种。

**SQL 写法约定**：所有表名都来自下面几份固定白名单常量，SQL 里的**取值**一律
走绑定参数——脚本里没有任何一处把外部输入拼进 SQL 字符串。

**为什么不走 ORM 的列对象**：迁移 0031 会把模型里的 ``tenant_id`` /
``binding_scope`` 列删掉。预检必须能在「模型已删列、库还没迁移」和「库已
迁移」两种状态下都跑，所以取租户取值一律**按表名**发 ``sa.text``，不碰
``table.c.tenant_id``——迁移落地之后那会直接抛 ``AttributeError``，
预检就废了（进程直接退出码 2，谁也拿不到结论）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import traceback
from contextlib import AsyncExitStack

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.db import SessionLocal
from app.core.db_separation import CLIENT_DOMAIN_TABLES, is_admin_domain_table
from app.models.admin_control import CasbinRule, OAuthRoleMapping

# 唯一允许存在的租户标识。其余取值都视为"库里还有多租户数据"。
DEFAULT_TENANT = "default"

#: 租户标识所在的列名。
TENANT_COLUMN = "tenant_id"

#: 权限绑定范围所在的列名。
BINDING_SCOPE_COLUMN = "binding_scope"

#: 表该在哪个库上查。
SOURCE_CLIENT = "client"
SOURCE_ADMIN = "admin"

#: 单个检查目标的状态。
STATUS_OK = "ok"
STATUS_ALREADY_MIGRATED = "already_migrated"
STATUS_TABLE_MISSING = "table_missing"
STATUS_COLUMN_MISSING = "column_missing"
STATUS_NO_PERMISSION = "no_permission"
STATUS_DB_UNREACHABLE = "db_unreachable"
STATUS_UNREGISTERED = "unregistered"

#: 默认阻塞预检的状态——"没查到"的三种情形。
#:
#: ``already_migrated``（租户相关列已被迁移删掉）、``column_missing`` 与
#: ``unregistered`` 都不阻塞：它们要么说明迁移已经生效，要么不影响"库里有没有
#: 多租户数据"这个结论。
BLOCKING_STATUSES = frozenset(
    {STATUS_TABLE_MISSING, STATUS_NO_PERMISSION, STATUS_DB_UNREACHABLE}
)

#: 这些列不存在 = 迁移 0031 已经生效（好消息，不是"没查到"）。
MIGRATED_AWAY_COLUMNS = frozenset({TENANT_COLUMN, BINDING_SCOPE_COLUMN})

# 白名单一：需要扫 tenant_id 取值的表。
#
# 覆盖模型层**全部**带 tenant_id 列的表——迁移 0031 会把这些列删掉，
# 漏掉一张就等于给迁移留了个静默丢数据的后门。
#
# 这里存的是**表名**而不是模型：迁移 0031 落地后模型里已经没有 tenant_id
# 列了，按表名发 SQL 才能在迁移前后都跑得起来（见模块 docstring）。
# 表名与模型的 ``__tablename__`` 一致。
TABLES: tuple[str, ...] = (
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

# 白名单二：可能出现 global / tenant 双份绑定的表，值是冲突判定的键列。
#
# 这些表的 tenant_id 可空：NULL 表示 global 绑定（不是租户数据），因此
# 扫 tenant_id 时会把 NULL 过滤掉；真正的冲突是**同一个权限键同时存在
# global 与 tenant 两种绑定范围**，迁移折叠绑定后语义会变，必须人工确认。
BINDING_CONFLICT_TABLES: dict[str, tuple[str, ...]] = {
    "admin_page_permission": (
        "page_code",
        "object_name",
        "action_name",
    ),
    "admin_component_permission": (
        "page_code",
        "component_code",
        "object_name",
        "action_name",
    ),
}

# 白名单三：没有 tenant_id 列、但直接决定迁移是否安全的授权表。
#
# 它们不在 ``TABLES`` 里（不扫租户取值），但要被查、也要在缺失清单里
# 带上**表名**，否则"casbin_rule 看不见"只能看到一个叫
# ``casbin_multi_domain`` 的检查项，看不出是哪张表出的问题。
EXTRA_CHECK_TABLES: tuple[str, ...] = ("casbin_rule", "oauth_role_mapping")

#: 每个检查项依赖哪几张表——缺失清单里用它把检查项换算成表名。
CHECK_SOURCES: dict[str, tuple[str, ...]] = {
    "binding_conflicts": ("admin_page_permission", "admin_component_permission"),
    "casbin_multi_domain": ("casbin_rule",),
    "role_rename_rows": ("oauth_role_mapping",),
    "non_default_providers": ("oauth_provider",),
}


def _admin_session_factory() -> AsyncSession:
    """返回一个管理域库的会话。

    管理库会话来自 ``services.admin_web.db.AdminSessionLocal``：
    ``ADMIN_DATABASE_URL`` 没配时它回落到主库地址（本地开发仍是同一个库），
    配了就连管理账号所在的库。

    刻意写成函数（而不是模块级导入的常量）：一是测试要能替换它来模拟
    "管理库看不见管理域表"；二是 ``services.admin_web.db`` 在 import 期就会
    建引擎，晚一点再 import 能让调用方的环境设置先生效。
    """
    from services.admin_web import db as admin_db

    return admin_db.AdminSessionLocal()


def _table_source(table_name: str) -> str:
    """这张表该在哪个库上查：管理域表走管理库，其余走客户端库。

    判定直接用 :func:`app.core.db_separation.is_admin_domain_table`——
    部署时靠它给两个账号分权限域，脚本不能自己另写一套前缀规则。
    """
    if is_admin_domain_table(table_name):
        return SOURCE_ADMIN
    return SOURCE_CLIENT


async def _schema(db: AsyncSession) -> dict[str, set[str]]:
    """返回库里每张表的列名集合（只读元数据查询）。

    表不存在就不在字典里；列不存在就不在对应集合里。
    """
    def _inspect(sync_session) -> dict[str, set[str]]:
        """在同步会话里读出"表名 → 列名集合"。"""
        inspector = sa.inspect(sync_session.get_bind())
        return {
            name: {col["name"] for col in inspector.get_columns(name)}
            for name in inspector.get_table_names()
        }

    return await db.run_sync(_inspect)


async def _safe_schema(db: AsyncSession) -> dict[str, set[str]] | None:
    """读库结构；库连不上时返回 ``None``（而不是抛异常）。

    返回 ``None`` 表示"这个库根本没连上"，与"表不存在"要区分开：
    前者是环境故障，后者是这张表真的没有。
    """
    try:
        return await _schema(db)
    except SQLAlchemyError:
        return None


def _missing_column_status(missing: set[str]) -> str:
    """按"缺了哪些列"给出状态。

    缺的全是租户相关列（``tenant_id`` / ``binding_scope``）→ 迁移已经生效，
    这是好消息（``already_migrated``），不阻塞；缺别的列 → 结构异常
    （``column_missing``），提示但不阻塞。
    """
    if missing and missing <= MIGRATED_AWAY_COLUMNS:
        return STATUS_ALREADY_MIGRATED
    return STATUS_COLUMN_MISSING


async def _scan_tenant_values(
    session: AsyncSession, schema: dict[str, set[str]] | None, table_name: str
) -> tuple[list[str], str]:
    """取一张表里出现过的 tenant_id 取值（去重、排序）。

    返回 ``(取值列表, 检查状态)``：

    - 表不存在 → ``table_missing``（阻塞）；
    - 表在但 ``tenant_id`` 列没了 → ``already_migrated``（迁移已生效，不阻塞）；
    - 没读权限 → ``no_permission``（阻塞）；
    - 库连不上 → ``db_unreachable``（阻塞）。

    **空列表不等于"干净"**——状态会如实记下来。

    表名来自白名单常量；**不碰 ORM 的列对象**：迁移 0031 落地后模型里已经
    没有 ``tenant_id`` 列，``table.c.tenant_id`` 会直接抛 ``AttributeError``，
    预检连报告都出不来。
    """
    if schema is None:
        return [], STATUS_DB_UNREACHABLE
    if table_name not in schema:
        return [], STATUS_TABLE_MISSING
    if TENANT_COLUMN not in schema[table_name]:
        return [], STATUS_ALREADY_MIGRATED
    try:
        result = await session.execute(
            sa.text(
                f"SELECT DISTINCT {TENANT_COLUMN} FROM {table_name}"  # noqa: S608 - 固定表名白名单
            )
        )
        values = result.scalars().all()
    except DBAPIError:
        return [], STATUS_NO_PERMISSION
    return sorted({str(v) for v in values if v is not None}), STATUS_OK


async def _scan_binding_conflicts(
    session: AsyncSession,
    schema: dict[str, set[str]] | None,
    table_name: str,
    key_columns: tuple[str, ...],
) -> tuple[list[tuple], str]:
    """找出同一权限键存在多种 binding_scope 的绑定。

    返回 ``(冲突列表, 检查状态)``；每组冲突是 (键列值..., 绑定范围数)。
    ``binding_scope`` 列已被迁移删掉时 → ``already_migrated``（不阻塞）。
    """
    if schema is None:
        return [], STATUS_DB_UNREACHABLE
    if table_name not in schema:
        return [], STATUS_TABLE_MISSING
    missing = {*key_columns, BINDING_SCOPE_COLUMN} - schema[table_name]
    if missing:
        return [], _missing_column_status(missing)
    key_sql = ", ".join(key_columns)
    try:
        result = await session.execute(
            sa.text(
                f"SELECT {key_sql}, COUNT(DISTINCT {BINDING_SCOPE_COLUMN}) AS scope_count "  # noqa: S608 - 固定表名白名单
                f"FROM {table_name} GROUP BY {key_sql} "
                f"HAVING COUNT(DISTINCT {BINDING_SCOPE_COLUMN}) > 1"
            )
        )
        rows = result.all()
    except DBAPIError:
        return [], STATUS_NO_PERMISSION
    return [tuple(row) for row in rows], STATUS_OK


async def _scan_casbin_multi_domain(
    session: AsyncSession, schema: dict[str, set[str]] | None
) -> tuple[list[tuple], str]:
    """找出在 Casbin ``g`` 规则里被指派了**多个不同 v2 取值**的用户。

    判据是：``ptype='g'`` 且 ``v0`` 以 ``user:`` 开头的主体，其 ``v2``
    （域/角色槽位）出现了两个以上不同的取值——多租户去掉后 Casbin 不再有域，
    这种跨域指派必须先由人处理。

    比设计文档略宽（设计只要求"多个 tenant:* 域"）：这里把任何 ``v2`` 取值
    不同都算进来，方向是保守的（更容易拦住人），不会漏放。
    """
    table = CasbinRule.__table__
    if schema is None:
        return [], STATUS_DB_UNREACHABLE
    if table.name not in schema:
        return [], STATUS_TABLE_MISSING
    missing = {"ptype", "v0", "v2"} - schema[table.name]
    if missing:
        return [], _missing_column_status(missing)
    domain_count = sa.func.count(sa.distinct(table.c.v2))
    stmt = (
        sa.select(table.c.v0, domain_count.label("domain_count"))
        .where(table.c.ptype == "g", table.c.v0.like("user:%"))
        .group_by(table.c.v0)
        .having(domain_count > 1)
    )
    try:
        rows = await session.execute(stmt)
    except DBAPIError:
        return [], STATUS_NO_PERMISSION
    return [tuple(row) for row in rows], STATUS_OK


async def _scan_role_rename_rows(
    session: AsyncSession, schema: dict[str, set[str]] | None
) -> tuple[int, str]:
    """统计待改名的 ``tenant_admin`` 角色映射行数（迁移会把它改成 ``admin``）。"""
    table = OAuthRoleMapping.__table__
    if schema is None:
        return 0, STATUS_DB_UNREACHABLE
    if table.name not in schema:
        return 0, STATUS_TABLE_MISSING
    if "role_code" not in schema[table.name]:
        return 0, _missing_column_status({"role_code"})
    try:
        count = await session.scalar(
            sa.select(sa.func.count())
            .select_from(table)
            .where(table.c.role_code == "tenant_admin")
        )
    except DBAPIError:
        return 0, STATUS_NO_PERMISSION
    return int(count or 0), STATUS_OK


async def _scan_non_default_providers(
    session: AsyncSession, schema: dict[str, set[str]] | None
) -> tuple[list[str], str]:
    """列出不属于 ``default`` 租户的 OAuth 供应商 code。

    ``tenant_id`` 列已被迁移删掉时 → ``already_migrated``（不阻塞）。
    """
    table_name = "oauth_provider"
    if schema is None:
        return [], STATUS_DB_UNREACHABLE
    if table_name not in schema:
        return [], STATUS_TABLE_MISSING
    missing = {"code", TENANT_COLUMN} - schema[table_name]
    if missing:
        return [], _missing_column_status(missing)
    try:
        result = await session.execute(
            sa.text(
                f"SELECT code FROM {table_name} "  # noqa: S608 - 固定表名白名单
                f"WHERE {TENANT_COLUMN} <> :tenant"
            ),
            {"tenant": DEFAULT_TENANT},
        )
        codes = result.scalars().all()
    except DBAPIError:
        return [], STATUS_NO_PERMISSION
    return sorted({str(code) for code in codes}), STATUS_OK


async def collect_report(
    db: AsyncSession, admin_db: AsyncSession | None = None
) -> dict[str, object]:
    """收集多租户预检报告（只读）。

    客户端域表在 ``db``（客户端库会话）上查；管理域表在管理库会话上查——
    没传 ``admin_db`` 时用 :func:`_admin_session_factory` 现开一个。

    **两个库的处理不对称**：客户端库连不上会直接抛异常（没有客户端库就谈不上
    "客户端域干净"）；管理库连不上不抛，记 ``db_unreachable`` 状态并判为不安全。
    下游（Task 3 / Task 4）直接调用本函数时请注意这个差别。

    Returns:
        五个契约键——``tables``（表名 → 该表出现过的 tenant 取值）、
        ``binding_conflicts``（global/tenant 双份绑定）、
        ``casbin_multi_domain``（跨域用户指派）、``role_rename_rows``
        （待改名的 ``tenant_admin`` 行数）、``non_default_providers``
        （非 default 租户的 OAuth 供应商 code）——外加：

        - ``table_sources``：每张表是在哪个库上查的；
        - ``table_status``：每张表（含 ``casbin_rule`` / ``oauth_role_mapping``）
          的检查状态；
        - ``check_status``：四个检查项的检查状态；
        - ``missing``：**没被真正查到**的目标清单（只含阻塞状态）。
    """
    async with AsyncExitStack() as stack:
        client_db = db
        if admin_db is None:
            admin_db = await stack.enter_async_context(_admin_session_factory())

        # 两个库的结构各读一次，后面所有判断都复用它。
        client_schema = await _schema(client_db)
        admin_schema = await _safe_schema(admin_db)

        tables: dict[str, list[str]] = {}
        table_sources: dict[str, str] = {}
        table_status: dict[str, str] = {}
        for name in TABLES:
            source = _table_source(name)
            table_sources[name] = source
            if source == SOURCE_ADMIN:
                values, status = await _scan_tenant_values(
                    admin_db, admin_schema, name
                )
            else:
                values, status = await _scan_tenant_values(
                    client_db, client_schema, name
                )
            if status == STATUS_OK and source == SOURCE_CLIENT:
                # 客户端域表必须在 CLIENT_DOMAIN_TABLES 里登记过；
                # 没登记的表按客户端域处理，但要标出来（权限边界没对齐）。
                if name.lower() not in CLIENT_DOMAIN_TABLES:
                    status = STATUS_UNREGISTERED
            tables[name] = values
            table_status[name] = status

        binding_conflicts: list[tuple] = []
        binding_status = STATUS_OK
        for name, key_columns in BINDING_CONFLICT_TABLES.items():
            conflicts, status = await _scan_binding_conflicts(
                admin_db, admin_schema, name, key_columns
            )
            binding_conflicts.extend(conflicts)
            if status != STATUS_OK:
                binding_status = status

        casbin_multi_domain, casbin_status = await _scan_casbin_multi_domain(
            admin_db, admin_schema
        )
        role_rename_rows, role_status = await _scan_role_rename_rows(
            admin_db, admin_schema
        )
        non_default_providers, providers_status = await _scan_non_default_providers(
            client_db, client_schema
        )

    check_status = {
        "binding_conflicts": binding_status,
        "casbin_multi_domain": casbin_status,
        "role_rename_rows": role_status,
        "non_default_providers": providers_status,
    }

    # 这两张授权表没有 tenant_id 列，不进 ``tables``，但要有自己的状态条目，
    # 否则缺失清单里只看得到检查项名，看不出是哪张表出的问题。
    for name in EXTRA_CHECK_TABLES:
        table_sources[name] = _table_source(name)
    table_status["casbin_rule"] = casbin_status
    table_status["oauth_role_mapping"] = role_status

    # 缺失清单只收**阻塞**状态；检查项如果能用它依赖的表名说明问题，就换成表名。
    missing_tables = {
        name
        for name, status in table_status.items()
        if status in BLOCKING_STATUSES
    }
    missing_checks = {
        name
        for name, status in check_status.items()
        if status in BLOCKING_STATUSES
        and not any(
            source in missing_tables for source in CHECK_SOURCES.get(name, ())
        )
    }
    missing = sorted(missing_tables | missing_checks)

    return {
        "tables": tables,
        "binding_conflicts": binding_conflicts,
        "casbin_multi_domain": casbin_multi_domain,
        "role_rename_rows": role_rename_rows,
        "non_default_providers": non_default_providers,
        "table_sources": table_sources,
        "table_status": table_status,
        "check_status": check_status,
        "missing": missing,
    }


def report_is_clean(
    report: dict[str, object], *, allow_missing: bool = False
) -> bool:
    """判断报告是否"干净"——可以放心执行删多租户的迁移。

    干净的含义：查到的内容里只剩 ``default`` 租户，没有 global/tenant 双份绑定，
    没有跨域的 Casbin 指派，没有非 default 租户的 OAuth 供应商，**而且该查的都
    查到了**（不能是"没查到所以没发现"）。

    ``already_migrated``（租户相关列已被迁移删掉）**不算不干净**——那是迁移已经
    生效的证据。

    Args:
        report: :func:`collect_report` 的返回值。
        allow_missing: 允许在"没查到"时放行。它放宽的是三种阻塞状态：
            ``table_missing``（表整个不存在）、``no_permission``（没读权限）、
            ``db_unreachable``（库连不上）。它**不放宽**"查到了脏数据"——
            有非 default 租户数据时永远判不干净。
    """
    tables = report.get("tables")
    if not isinstance(tables, dict):
        return False
    for values in tables.values():
        if any(value != DEFAULT_TENANT for value in values):
            return False
    if (
        report.get("binding_conflicts")
        or report.get("casbin_multi_domain")
        or report.get("non_default_providers")
    ):
        return False
    missing = report.get("missing")
    if not isinstance(missing, list):
        # 报告里连"查到了什么、没查到什么"都没有 → 无法证明干净。
        return False
    if missing and not allow_missing:
        return False
    return True


async def _run(allow_missing: bool = False) -> int:
    """跑一次预检并打印报告；返回进程退出码。"""
    try:
        async with SessionLocal() as db:
            report = await collect_report(db)
    except Exception as exc:  # noqa: BLE001 - 预检跑不起来一律退出码 2
        print(f"预检无法完成：{exc!r}", file=sys.stderr)
        traceback.print_exc()
        return 2

    for key, value in report.items():
        print(f"{key}: {value}")

    table_status = report.get("table_status") or {}
    check_status = report.get("check_status") or {}
    missing = report.get("missing") or []
    if missing:
        print("以下目标没有被真正查到，不能当作干净：", file=sys.stderr)
        for name in missing:
            status = table_status.get(name) or check_status.get(name)
            print(f"  - {name}: {status}", file=sys.stderr)

    migrated = sorted(
        name
        for name, status in table_status.items()
        if status == STATUS_ALREADY_MIGRATED
    )
    warnings = sorted(
        name
        for name, status in table_status.items()
        if status in (STATUS_COLUMN_MISSING, STATUS_UNREGISTERED)
    )
    if warnings:
        print(
            "提示：以下目标结构与预期不符（未阻塞预检）：" + ", ".join(warnings),
            file=sys.stderr,
        )

    if not report_is_clean(report, allow_missing=allow_missing):
        print(
            "预检未通过：存在多租户数据，或有目标没被真正查到，迁移中止。",
            file=sys.stderr,
        )
        return 1
    if missing:
        print(
            "按 --allow-missing 放行：以下目标没有被真正检查过 —— "
            + ", ".join(missing)
        )
    if migrated:
        print(
            "已确认单租户结构：以下目标的租户相关列已不存在（迁移已生效）—— "
            + ", ".join(migrated)
        )
        print("预检通过：库中不存在多租户数据。")
    else:
        print("预检通过：可以执行 0031_drop_tenant。")
    return 0


def main() -> None:
    """CLI 入口：发现问题时以退出码 1 中止，预检跑不起来时退出码 2。

    ``--allow-missing`` 允许在"没查到"时放行——放宽的是 ``table_missing`` /
    ``no_permission`` / ``db_unreachable`` 三种状态；这是显式的人工决定，
    会在输出里写明。它**不放宽**"查到了脏数据"。
    """
    parser = argparse.ArgumentParser(
        prog="python -m scripts.tenant_preflight",
        description="删除多租户前的只读预检：发现非 default 租户数据即中止迁移。",
    )
    parser.add_argument(
        "--allow-missing",
        action="store_true",
        help=(
            "允许在目标表整个不存在 / 没有读权限 / 库连不上时放行"
            "（不放宽已查到的脏数据）"
        ),
    )
    args = parser.parse_args()
    try:
        code = asyncio.run(_run(allow_missing=args.allow_missing))
    except Exception as exc:  # noqa: BLE001 - 预检跑不起来一律退出码 2
        print(f"预检无法完成：{exc!r}", file=sys.stderr)
        traceback.print_exc()
        code = 2
    raise SystemExit(code)


if __name__ == "__main__":
    main()
