"""管理端容器入口：先跑数据库迁移，再把进程交给 uvicorn。

为什么要做进容器入口：``services/admin_web/README.md`` 的启动顺序写的是
「先 ``alembic upgrade head``，再起 uvicorn」，但镜像里没人做第一步。首次部署
时 admin-web 启动即查 ``super_admin_account``，表不存在就抛
``psycopg.errors.UndefinedTable`` 然后退出——看起来像代码坏了，实际只是少跑
了一次迁移。

三个刻意的选择：

1. **迁移目标走 ``ADMIN_DATABASE_URL``**：``alembic/env.py`` 读的是
   ``settings.database_url``（即 ``DATABASE_URL``），而管理端用的是**独立**库。
   这里只在**迁移子进程**的环境里把 ``DATABASE_URL`` 覆盖成管理端地址，
   不改本进程的环境——否则应用自己会连错库。
2. **迁移失败不静默**：唯一例外是「命令失败，但当前版本已经是 head」，那说明
   另一个副本刚刚迁移完（多副本同时启动）。真的失败就退出，绝不带着旧结构
   对外服务。
3. **迁移完 ``exec`` 掉自己**：让 uvicorn 直接成为容器里的主进程，SIGTERM
   才能传到它手上；留一层父进程会拖慢优雅停机，也是僵尸进程的来源。
4. **同库部署时补授权**：``DATABASE_URL`` 与 ``ADMIN_DATABASE_URL`` 指向
   **同一个库**、用两个账号时，谁跑迁移谁就是新表的 owner。管理账号跑迁移
   建出来的新表，应用账号**没有权限**（PG 的权限是按表给的）——应用侧一访问
   就是 ``permission denied``。所以同库时迁移完要把**自己拥有的表**上的读写
   权限授予应用账号；分库时**不授**（让客户端账号能读管理端的表正是
   「分库分账号」要禁止的）。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence

from app.core.db_grants import (
    app_role_from_url,
    grant_app_role,
    owned_tables,
    same_database,
)
from app.core.db_separation import enforce_separation

DEFAULT_COMMAND = (
    "uvicorn",
    "services.admin_web.app:app",
    "--host",
    "0.0.0.0",
    "--port",
    "8001",
)

_FALSE_VALUES = frozenset({"0", "false", "no", "off"})
_REVISION_LINE = re.compile(r"^\s*([0-9A-Za-z_]+)")


def resolve_database_url(environ: Mapping[str, str]) -> str:
    """取迁移目标库：优先 ``ADMIN_DATABASE_URL``，没有才回落到 ``DATABASE_URL``。

    返回值可能是空串（两个都没配），由调用方决定怎么处理。
    """
    admin = (environ.get("ADMIN_DATABASE_URL") or "").strip()
    if admin:
        return admin
    return (environ.get("DATABASE_URL") or "").strip()


def migrations_disabled(environ: Mapping[str, str]) -> bool:
    """``ADMIN_MIGRATE_ON_START`` 是否明确关闭（默认开启）。

    留这个开关是为了「迁移由外部流水线负责」的部署方式：那时重复迁移既不必要，
    也可能和多副本抢锁。
    """
    raw = (environ.get("ADMIN_MIGRATE_ON_START") or "").strip().lower()
    return raw in _FALSE_VALUES


def _revisions(runner, args: list[str], env: Mapping[str, str]) -> set[str]:
    """跑一条 alembic 只读命令，把输出里的 revision 抓出来。"""
    result = runner(
        [sys.executable, "-m", "alembic", *args],
        env=dict(env),
        capture_output=True,
        text=True,
    )
    if getattr(result, "returncode", 1) != 0:
        return set()
    found: set[str] = set()
    for line in (result.stdout or "").splitlines():
        match = _REVISION_LINE.match(line)
        if match and not line.strip().lower().startswith(("info", "running", "context")):
            found.add(match.group(1))
    return found


def is_at_head(runner, env: Mapping[str, str]) -> bool:
    """当前库是否已经对齐 head。

    用来区分「迁移失败」与「另一个副本刚迁完，这一份重复执行失败」。
    """
    current = _revisions(runner, ["current"], env)
    heads = _revisions(runner, ["heads"], env)
    return bool(heads) and heads <= current


def owned_table_names(url: str, *, engine_factory=None) -> set[str]:
    """列出该账号在目标库里拥有的表（失败时返回空集）。"""
    factory = engine_factory or _default_engine
    engine = None
    try:
        engine = factory(url)
        with engine.begin() as conn:
            return owned_tables(conn)
    except Exception:  # noqa: BLE001 - 读不到就当作「没有」
        return set()
    finally:
        if engine is not None:
            try:
                engine.dispose()
            except Exception:  # noqa: BLE001
                pass


def grant_shared_database_privileges(
    admin_url: str,
    app_url: str,
    *,
    new_tables: set[str] | None = None,
    engine_factory=None,
) -> int:
    """同库部署时，把**这次迁移新建的表**授权给应用账号。

    **只在两个 URL 指向同一个库时才做**：分库部署下让客户端账号能读管理端的
    表，正是「分库分账号」要禁止的事。

    ``new_tables`` 必须是**明确的新建表集合**：把「我拥有的所有表」授出去，
    等于把 ``super_admin_account`` 的口令摘要交给客户端账号——那是明令禁止的。

    授权失败只记日志、不抛异常——它是补救措施，不该把管理端拖下水。
    """
    if not same_database(admin_url, app_url):
        return 0
    if not new_tables:
        return 0
    role = app_role_from_url(app_url)
    if not role:
        return 0
    factory = engine_factory or _default_engine
    engine = None
    try:
        engine = factory(admin_url)
        with engine.begin() as conn:
            return grant_app_role(conn, role, set(new_tables))
    except Exception:  # noqa: BLE001 - 授权失败不该让管理端起不来
        print(
            "[entrypoint] 补授权失败（应用账号可能访问不了管理端新建的表）",
            file=sys.stderr,
            flush=True,
        )
        return 0
    finally:
        if engine is not None:
            try:
                engine.dispose()
            except Exception:  # noqa: BLE001
                pass


def enforce_account_separation(
    admin_url: str,
    app_url: str,
    *,
    engine_factory=None,
) -> object | None:
    """同库部署时，收回客户端账号在**管理域表**上的权限。

    这一步与「给新表补授权」是两件事：

    - 补授权解决**客户端够不着**（表是管理账号建的）；
    - 分离解决**客户端看得太多**（管理域表被宽授权授了出去）——
      包括 ``super_admin_account`` 的口令摘要与
      ``super_admin_password_reset`` 的待生效新口令。

    权限操作必须用**管理账号**的连接：PG 撤别人的权限要求执行者是表的
    owner。失败只记日志、不抛异常——管理端不该因为一次权限整理起不来，
    但**必须留痕**（日志里写清楚还有哪些表没撤干净）。
    """
    if not same_database(admin_url, app_url):
        return None
    role = app_role_from_url(app_url)
    if not role:
        return None
    factory = engine_factory or _default_engine
    engine = None
    try:
        engine = factory(admin_url)
        with engine.begin() as conn:
            return enforce_separation(conn, role)
    except Exception as exc:  # noqa: BLE001 - 分离失败不该把管理端拖下水
        print(
            f"[entrypoint] 账号权限域分离失败（客户端账号可能仍能读管理域表）："
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return None
    finally:
        if engine is not None:
            try:
                engine.dispose()
            except Exception:  # noqa: BLE001
                pass


def _default_engine(url: str):
    """按 URL 建一个同步引擎（只用于授权这一下）。"""
    from sqlalchemy import create_engine

    return create_engine(url)


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    runner=subprocess.run,
    exec_to=os.execvp,
    granter=grant_shared_database_privileges,
    snapshot=owned_table_names,
    separator=enforce_account_separation,
) -> int:
    """跑迁移，然后把进程换成 ``argv``。

    ``runner`` 与 ``exec_to`` 可注入，测试里不需要真的连库或真的 exec。
    """
    env = dict(os.environ if environ is None else environ)
    command = list(DEFAULT_COMMAND if argv is None else argv)
    admin_url = resolve_database_url(env)
    app_url = (env.get("DATABASE_URL") or "").strip()
    shared = bool(admin_url and app_url and same_database(admin_url, app_url))
    # 迁移前先记下自己拥有哪些表：迁移后的差集就是「这次新建的表」，
    # 也只有这批表才需要授给应用账号（见 db_grants 的模块说明）。
    before_tables = snapshot(admin_url) if shared else set()

    if migrations_disabled(env):
        print("[entrypoint] ADMIN_MIGRATE_ON_START 已关闭，跳过数据库迁移", flush=True)
    else:
        target = resolve_database_url(env)
        if not target:
            print(
                "[entrypoint] 既没有 ADMIN_DATABASE_URL 也没有 DATABASE_URL，无法迁移",
                file=sys.stderr,
                flush=True,
            )
            return 2
        migration_env = {**env, "DATABASE_URL": target}
        print("[entrypoint] 迁移数据库结构（alembic upgrade head）…", flush=True)
        result = runner(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            env=migration_env,
        )
        if getattr(result, "returncode", 1) != 0:
            if is_at_head(runner, migration_env):
                print(
                    "[entrypoint] 迁移命令返回非零，但库已经是 head——"
                    "可能另一个副本刚刚迁移完，继续启动",
                    file=sys.stderr,
                    flush=True,
                )
            else:
                print(
                    "[entrypoint] 数据库迁移失败，管理端不会带着旧结构启动",
                    file=sys.stderr,
                    flush=True,
                )
                return getattr(result, "returncode", 1) or 1
        print("[entrypoint] 迁移完成", flush=True)

    # 同库部署的补救：管理账号建的表要能被应用账号访问（见模块 docstring 第 4 条）。
    if shared:
        after_tables = snapshot(admin_url)
        new_tables = after_tables - before_tables
        granted = granter(admin_url, app_url, new_tables=new_tables)
        if granted:
            print(
                f"[entrypoint] 同库部署：已把本次新建的 {granted} 张表的读写权限"
                "授予应用账号",
                flush=True,
            )

        # 收回客户端账号在管理域表上的权限（宽授权的遗留）。
        report = separator(admin_url, app_url)
        if report is not None:
            leaks = getattr(report, "leaks", ())
            if leaks:
                print(
                    "[entrypoint] 警告：客户端账号仍可读管理域表："
                    + "、".join(sorted(leaks)),
                    file=sys.stderr,
                    flush=True,
                )
            else:
                print(
                    "[entrypoint] 同库部署：客户端账号与管理账号已按权限域分离"
                    "（管理域表不可读）",
                    flush=True,
                )

    exec_to(command[0], command)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

