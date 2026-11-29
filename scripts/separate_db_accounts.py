"""客户端账号与管理账号的权限域分离（命令行）。

## 用法

```bash
# 体检：只看客户端账号还能读哪些管理域表，不改任何权限
python -m scripts.separate_db_accounts --check

# 执行分离：撤销管理域权限、补齐客户端域权限、收回默认权限
python -m scripts.separate_db_accounts --apply
```

连接串来自环境变量（也兼容项目根目录的 ``.env``）：

- ``ADMIN_DATABASE_URL`` —— **管理账号**的连接串。权限操作必须用它：
  PG 撤��别人的权限要求执行者是表的 owner。
- ``DATABASE_URL`` —— 客户端账号的连接串。用来取出客户端账号名。

两个 URL 指向**不同的库**时不做任何事——分库本来就是各自独立，没有
「互相可见」的问题。

退出码：``0`` 表示分离彻底（或分库，无需处理）；``1`` 表示检查未通过
（管理域表仍可读）；``2`` 表示配置不足，没法执行。

细节与表清单见 :mod:`app.core.db_separation`。
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass

from sqlalchemy import create_engine

from app.core.db_separation import (
    SeparationReport,
    enforce_separation,
    role_readable_tables,
)
from app.core.db_grants import app_role_from_url, same_database


@dataclass(frozen=True)
class SeparationOutcome:
    """一次检查/执行的结论。"""

    applied: bool
    report: SeparationReport
    client_role: str
    skipped_reason: str = ""


def _engine(url: str):
    """按 URL 建一个同步引擎。"""
    return create_engine(url)


def run(
    admin_url: str,
    app_url: str,
    *,
    apply: bool = False,
) -> SeparationOutcome:
    """执行（或只检查）一次权限域分离。

    Args:
        admin_url: 管理账号连接串。
        app_url: 客户端账号连接串。
        apply: ``True`` 表示真的改权限；``False`` 只体检。
    """
    client_role = app_role_from_url(app_url)
    if not client_role:
        raise ValueError("客户端连接串里没有账号名")
    if not same_database(admin_url, app_url):
        return SeparationOutcome(
            applied=False,
            report=SeparationReport(),
            client_role=client_role,
            skipped_reason="两个账号不在同一个库，各自独立，无需处理",
        )

    engine = _engine(admin_url)
    try:
        if apply:
            report = enforce_separation(engine, client_role)
        else:
            report = _inspect(engine, client_role)
    finally:
        engine.dispose()
    return SeparationOutcome(applied=apply, report=report, client_role=client_role)


def _inspect(engine, client_role: str) -> SeparationReport:
    """只体检：列出客户端账号还能读哪些管理域表。

    这里不写权限，因此用**客户端账号自己的连接**来查有效权限更贴近运行时
    的真实体验——但 PG 的 ``has_table_privilege`` 本来就是按角色判定的，
    用管理账号查也一致。
    """
    from app.core.db_separation import classify_tables, list_public_tables

    with engine.begin() as conn:
        domains = classify_tables(list_public_tables(conn))
        readable = role_readable_tables(conn, client_role)
    leaks = frozenset(table for table in domains.admin if table in readable)
    return SeparationReport(
        admin_tables=domains.admin,
        client_tables=domains.client | domains.unknown,
        unknown_tables=domains.unknown,
        leaks=leaks,
    )


def _print_report(outcome: SeparationOutcome) -> None:
    """打印人话报告。"""
    report = outcome.report
    print("=" * 60)
    print("  客户端账号 / 管理账号 权限域体检")
    print("=" * 60)
    print(f"客户端账号：{outcome.client_role}")
    if outcome.skipped_reason:
        print(f"跳过：{outcome.skipped_reason}")
        return
    print(f"管理域表（客户端不得可读）：{len(report.admin_tables)} 张")
    for table in sorted(report.admin_tables):
        print(f"  - {table}")
    print(f"客户端域表：{len(report.client_tables)} 张")
    if report.unknown_tables:
        print(
            "  ⚠ 未登记的表（按客户端域处理，请补进 CLIENT_DOMAIN_TABLES）："
            + "、".join(sorted(report.unknown_tables))
        )
    if outcome.applied:
        print(f"已撤销管理域权限的表：{report.revoked} 张")
        print(f"已授予客户端域权限的表：{report.granted} 张")
    if report.leaks:
        print("❌ 客户端账号仍可读以下管理域表：")
        for table in sorted(report.leaks):
            print(f"  - {table}")
        print("   执行 `python -m scripts.separate_db_accounts --apply` 收回。")
    else:
        print("✅ 客户端账号读不到任何管理域表，两边已各自独立。")
    print("=" * 60)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(
        description="检查并执行客户端账号与管理账号的权限域分离",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--check",
        action="store_true",
        help="只体检，不改权限（默认行为）",
    )
    group.add_argument(
        "--apply",
        action="store_true",
        help="执行分离：撤销管理域权限、补齐客户端域权限",
    )
    args = parser.parse_args(argv)

    admin_url = (os.environ.get("ADMIN_DATABASE_URL") or "").strip()
    app_url = (os.environ.get("DATABASE_URL") or "").strip()
    if not admin_url:
        print("缺少 ADMIN_DATABASE_URL（管理账号连接串）", file=sys.stderr)
        return 2
    if not app_url:
        print("缺少 DATABASE_URL（客户端账号连接串）", file=sys.stderr)
        return 2

    try:
        outcome = run(admin_url, app_url, apply=bool(args.apply))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - 命令行工具要把原因说清楚
        print(f"执行失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    _print_report(outcome)
    if outcome.skipped_reason:
        return 0
    return 0 if outcome.report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
