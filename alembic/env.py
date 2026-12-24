"""Alembic 环境：异步引擎 + 自动取 URL。

迁移目标库与运行时用同一个 ``DATABASE_URL``，避免「迁移到 A 库、服务连 B 库」。
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config
from sqlalchemy import pool

from app.config.settings import settings
from app.models import Base  # noqa: F401  确保所有表都注册到 metadata

config = context.config
# **百分号要转义**：alembic 的配置走 configparser 的插值语法，URL 里的 ``%``
# 会被当成插值占位符。密码里含 ``@ : / %`` 时必须编码成 ``%40`` 之类，于是
# 这里会直接抛 "invalid interpolation syntax"——**在连库之前**就退出，
# 服务本身用同一个 URL 却能正常启动：能跑但迁移跑不了。
# 转义成 ``%%`` 之后，configparser 会把它还原回 ``%``。
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _pin_schema(connection: Connection) -> None:
    """把迁移的 ``search_path`` 钉在 ``public``。

    PG 的默认 ``search_path`` 是 ``"$user", public``——**个人 schema 排在前面**。
    如果某个账号恰好有同名 schema，迁移建出来的新表就会落进那个 schema，
    而应用侧按自己的 search_path 找表时**根本看不到它**（表存在，但应用像
    没建过一样报「表不存在」）。

    这里显式钉成 ``public``：应用侧的表都在那里，迁移与应用必须落在同一个
    schema，否则「迁移成功」和「应用能用」是两件事。
    """
    if connection.dialect.name != "postgresql":
        return
    connection.execute(text("SET search_path TO public"))
    # **执行完必须提交**：``SET`` 也是一条 SQL，SQLAlchemy 2.0 会因此在这条
    # 连接上隐式开启事务（autobegin）。带着这个开着的事务去 ``configure``，
    # alembic 会把连接判成「已在外部事务里」（``_in_external_transaction``），
    # 于是不再自己开/提交事务——每条 ``Running upgrade ...`` 照常打印、最后
    # 还打印「迁移完成」，整轮迁移却在连接关闭时被悄悄回滚，库里一张表都没有。
    # ``SET``（非 ``LOCAL``）在提交后对本会话继续生效，提交既不丢 ``search_path``，
    # 又把事务交回给 alembic 的 ``transaction_per_migration``。
    connection.commit()


def _configure(connection: Connection) -> None:
    """在线模式的 alembic 配置：连类型一起比 + SQLite 用 batch 改表。

    ``compare_type`` 防「只改了列名没改类型」漏检；``render_as_batch`` 让
    SQLite 的 ALTER（加列/改约束）走临时表重建，否则生成不出可执行迁移。

    ``transaction_per_migration=True`` 是**每个迁移各自开一个事务**，不是
    「关闭事务包裹」——后者是 ``transactional_ddl=False``。这里要前者的原因：
    MySQL 的 DDL 会隐式提交，把多条 ALTER 塞进同一个事务既做不到原子，
    中途失败还会留下「改了一半」的表。按迁移独立提交，失败粒度反而更清晰。
    """
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        transaction_per_migration=True,
        render_as_batch=connection.dialect.name == "sqlite",
    )


def run_migrations_offline() -> None:
    """离线模式（``alembic upgrade head --sql``）：只生成 SQL，不连库。

    ``literal_binds=True`` 把参数直接写进 SQL 文本，否则脚本里还是 ``?``，
    贴到别的客户端执行不了。
    """
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def _do_run_migrations(connection: Connection) -> None:
    """同步侧的迁移入口，供 ``run_sync`` 从 async 连接调用。"""
    _pin_schema(connection)
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """在线模式：用异步引擎连库，把同步的 alembic 上下文 ``run_sync`` 过去。

    ``poolclass=pool.NullPool`` + 末尾 ``dispose()``：迁移是一次性动作，
    不需要连接池，留着只会让子进程结束时挂住（SQLite 文件锁）。
    """
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(_do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
