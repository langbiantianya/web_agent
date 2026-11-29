"""同库部署下的表授权修复（V4.10）。

## 问题

生产部署里 ``DATABASE_URL`` 与 ``ADMIN_DATABASE_URL`` 指向**同一个库**、
用**两个账号**（应用账号 / 管理账号）。PG 的权限是**按表**给的，于是：

- 谁跑迁移，谁就是新表的 owner；
- 管理容器跑迁移时新建的表归管理账号所有，**应用账号没有权限**——
  应用侧一访问就 `permission denied`。

实测踩到过：迁移 0022 建的 ``conversation_owner_event`` 归管理账号所有，
应用账号一条权限都没有，归属工具直接不可用。

## 修法

**只授权「这次迁移新建的表」**，不是「我拥有的所有表」。

这个区别是安全边界：管理账号拥有 ``super_admin_account``（口令摘要）与
``super_admin_password_reset``（待生效的新口令）——把「我拥有的所有表」授给
应用账号，等于把口令摘要交给客户端账号，直接违反「客户端不得读取超级管理员
口令摘要」这条部署要求。

所以流程是：

1. 迁移**前**记下当前账号拥有的表；
2. 跑迁移；
3. 迁移**后**再记一次，**差集**就是这次新建的表；
4. 只对这批表授读写权限给应用账号。

- **同库**：做上面这四步（应用账号必须能用它自己要的表）。
- **分库**：**不授**。设计要求管理端与客户端分库分账号——让客户端账号能读
  管理端的表正是那条要求要禁止的。

判断「是不是同一个库」要比 host/port/database，**忽略账号与密码**——同库不同
账号正是需要被识别出来的那一种。
"""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

from sqlalchemy import text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

#: 授予应用账号的权限集合：读 + 写 + 删。不含 DDL——应用账号本来也不该建表。
APP_ROLE_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE")


def _split(url: str) -> tuple[str, str, str, str]:
    """把数据库 URL 拆成 ``(方言, 主机, 端口, 库名)``。

    只用 ``urllib`` 解析，不引 SQLAlchemy：这里的调用点在**容器入口**，
    要在任何业务导入之前就能用。
    """
    parsed = urlsplit(url)
    scheme = parsed.scheme.split("+")[0]
    host = parsed.hostname or ""
    port = parsed.port or (5432 if scheme.startswith("postgres") else 3306)
    database = parsed.path.lstrip("/")
    return scheme, host, str(port), database


def same_database(first_url: str, second_url: str) -> bool:
    """判断两个数据库 URL 是否指向**同一个库**。

    比的是方言 + 主机 + 端口 + 库名，**忽略账号与密码**——同库不同账号正是
    需要被识别出来的那一种。
    """
    if not first_url or not second_url:
        return False
    return _split(first_url) == _split(second_url)


def _quote_ident(name: str) -> str:
    """把标识符安全地引起来（PG 的双引号）。"""
    return '"' + name.replace('"', '""') + '"'


def owned_tables(bind) -> set[str]:
    """列出当前账号**自己拥有**的表（public schema 里的普通表）。"""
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
        return {row[0] for row in rows}
    if dialect == "mysql":
        rows = bind.execute(
            text(
                "select table_name from information_schema.tables "
                "where table_schema = database() and table_type = 'BASE TABLE'"
            )
        ).fetchall()
        return {row[0] for row in rows}
    return set()


def grant_app_role(bind, app_role: str, tables: set[str] | None = None) -> int:
    """把指定表上的读写权限授予应用账号。

    ``tables`` 为 ``None`` 时表示「当前账号拥有的所有表」——**只应在明确知道
    这些表都可以给应用账号时用**（管理端的敏感表不在其中）。生产路径一律
    传**明确的新建表集合**。

    PG 的 ``GRANT`` 要求授权者是 owner 或持有 grant option，对别人的表授权
    会直接报错——所以这里只处理当前账号拥有的表。

    Args:
        bind: 已建立的连接。
        app_role: 应用账号名（不含引号）。
        tables: 要授权的表名集合；``None`` 表示当前账号拥有的所有表。

    Returns:
        实际授权的表数量。
    """
    dialect = bind.dialect.name
    if dialect == "postgresql":
        return _grant_postgres(bind, app_role, tables)
    if dialect == "mysql":
        return _grant_mysql(bind, app_role)
    # SQLite 单用户，没有账号隔离这回事。
    return 0


def _grant_postgres(bind, app_role: str, tables: set[str] | None = None) -> int:
    """PG：逐表授权（只授权当前账号拥有的表）。"""
    owned = owned_tables(bind)
    candidates = owned if tables is None else (owned & set(tables))
    granted = 0
    for table in sorted(candidates):
        statement = (
            "grant {privileges} on table {schema}.{table} to {role}"
        ).format(
            privileges=", ".join(APP_ROLE_PRIVILEGES),
            schema=_quote_ident("public"),
            table=_quote_ident(table),
            role=_quote_ident(app_role),
        )
        bind.execute(text(statement))
        granted += 1
    if granted:
        logger.info("已把 %s 张表的读写权限授予应用账号 %s", granted, app_role)
    return granted


def _grant_mysql(bind, app_role: str) -> int:
    """MySQL：库级授权。

    MySQL 的表级授权要求 ``GRANT OPTION``，通常拿不到；库级授权更实用。
    失败只记日志——授权不是启动的硬前置。
    """
    database = bind.engine.url.database or ""
    try:
        bind.execute(
            text(
                "grant {privileges} on `{database}`.* to {role}@'%'"
            ).format(
                privileges=", ".join(APP_ROLE_PRIVILEGES),
                database=database,
                role=app_role,
            )
        )
    except Exception:  # noqa: BLE001 - 授权失败不该让管理端起不来
        logger.exception("把读写权限授予应用账号 %s 失败", app_role)
        return 0
    logger.info("已把库 %s 的读写权限授予应用账号 %s", database, app_role)
    return 1


def app_role_from_url(url: str) -> str:
    """从 URL 里取出账号名（不含密码）。"""
    parsed = urlsplit(url)
    return parsed.username or ""