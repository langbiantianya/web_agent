"""删除多租户前的只读预检脚本测试。"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from scripts import tenant_preflight
from scripts.tenant_preflight import collect_report, main, report_is_clean

ROOT = Path(__file__).resolve().parents[1]

#: 迁移 0031 的前一个版本——"库还没迁移"时数据库停在这里。
PRE_MIGRATION_REVISION = "c3f7a9b2d4e6"


def _session_factory_for(path):
    """造一个指向指定 SQLite 文件的会话工厂（用来模拟"另一个库"）。"""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    return async_sessionmaker(bind=engine, expire_on_commit=False)


def _run_alembic_upgrade(target: str, db_path: Path) -> None:
    """在临时库上跑 ``alembic upgrade`` 到指定版本。

    必须用子进程：当前进程里已经建好的 engine 会持有 SQLite 连接，
    alembic 再去改同一个库会撞文件锁。
    """
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db_path.as_posix()}"}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", target],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture(scope="module")
def pre_migration_db(tmp_path_factory) -> Path:
    """停在 0030 的库——**模型已删列、库还没迁移**的那种形态。

    预检必须在这个形态下仍然读得到 ``tenant_id``，否则脏数据会被静默放行。
    """
    db_path = tmp_path_factory.mktemp("pre_migration") / "pre_migration.db"
    _run_alembic_upgrade(PRE_MIGRATION_REVISION, db_path)
    return db_path


@pytest.fixture(scope="module")
def migrated_db(tmp_path_factory) -> Path:
    """升到 head（0031）的库——**库已迁移**的那种形态。

    租户相关列已经没了，预检必须判成"已经是单租户"而不是"没查到"。
    """
    db_path = tmp_path_factory.mktemp("migrated") / "migrated.db"
    _run_alembic_upgrade("head", db_path)
    return db_path


def _load_migration_0031():
    """把迁移 0031 单独加载进来（模块名以数字开头，只能按路径加载）。"""
    import importlib.util

    path = ROOT / "alembic" / "versions" / "0031_drop_tenant.py"
    spec = importlib.util.spec_from_file_location("migration_0031", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _drop_tenant_columns(schema: dict[str, set[str]]) -> dict[str, set[str]]:
    """模拟迁移 0031 之后的结构：租户相关列（tenant_id / binding_scope）已被删掉。"""
    dropped = {name: {"tenant_id"} for name in schema}
    for name in ("admin_page_permission", "admin_component_permission"):
        if name in dropped:
            dropped[name] |= {"binding_scope"}
    return {
        name: columns - dropped.get(name, set())
        for name, columns in schema.items()
    }


def test_whitelist_matches_migration_targets() -> None:
    """预检的白名单必须与迁移 0031 的目标表**完全一致**。

    少一张 = 迁移会静默丢掉那张表里的多租户数据；多一张 = 预检会一直报
    "表不存在"，把迁移卡死。
    """
    migration = _load_migration_0031()
    assert set(migration.PREFLIGHT_TABLES) == set(tenant_preflight.TABLES)


def test_models_no_longer_carry_tenant_columns() -> None:
    """模型层不该再有 tenant_id / binding_scope 列——迁移 0031 已经落地。"""
    from app.models import Base
    import app.models  # noqa: F401  - 确保所有模型都已导入注册表

    offenders = [
        mapper.local_table.name
        for mapper in Base.registry.mappers
        if "tenant_id" in mapper.local_table.c
        or "binding_scope" in mapper.local_table.c
    ]
    assert not offenders, f"模型层还有租户列：{offenders}"


async def test_clean_single_tenant(db: AsyncSession) -> None:
    """库里只有 default 租户时预检必须放行。"""
    report = await collect_report(db)
    assert report_is_clean(report) is True


def test_cli_exits_zero_when_clean(monkeypatch) -> None:
    """CLI 的真正出口是 SystemExit——干净时退出码 0。"""
    monkeypatch.setattr(sys, "argv", ["tenant_preflight"])
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 0


async def test_dirty_when_two_tenants(pre_migration_db: Path) -> None:
    """出现非 default 租户时预检必须拦下。

    这里用的是**迁移 0031 之前的库**：模型层已经没有 ``tenant_id`` 列了，
    预检必须仍然按表名读得到那一列——否则脏数据会被静默放行。
    """
    factory = _session_factory_for(pre_migration_db)
    async with factory() as session:
        await session.execute(
            sa.text(
                "INSERT INTO agent (code, tenant_id, name, description, system_prompt,"
                " model, base_url, api_key_cipher, temperature, max_tokens, enabled,"
                " version) VALUES ('preflight-a', :tenant, 'a', '', 'x', 'm',"
                " 'http://127.0.0.1:1/v1', 'x', 0.7, 2048, 1, 1)"
            ),
            {"tenant": "tenant-a"},
        )
        await session.commit()
        report = await collect_report(session, admin_db=session)
    assert "tenant-a" in report["tables"]["agent"]
    assert report_is_clean(report) is False


async def test_admin_audit_event_tenant_is_detected(pre_migration_db: Path) -> None:
    """``admin_audit_event`` 也带 tenant_id，漏扫它等于放行脏数据。"""
    factory = _session_factory_for(pre_migration_db)
    async with factory() as session:
        await session.execute(
            sa.text(
                "INSERT INTO admin_audit_event (actor_kind, actor_username, tenant_id,"
                " action, target_type, target_id, outcome) VALUES"
                " ('user', 'preflight', :tenant, 'agent.update', 'agent', '1',"
                " 'success')"
            ),
            {"tenant": "tenant-x"},
        )
        await session.commit()
        report = await collect_report(session, admin_db=session)
    assert "tenant-x" in report["tables"]["admin_audit_event"]
    assert report_is_clean(report) is False


async def test_non_default_provider_is_detected(pre_migration_db: Path) -> None:
    """非 default 租户的 OAuth 供应商必须被点名——删列后它会变成客户端可登录。"""
    factory = _session_factory_for(pre_migration_db)
    async with factory() as session:
        await session.execute(
            sa.text(
                "INSERT INTO oauth_provider (tenant_id, code, display_name, issuer,"
                " client_id) VALUES (:tenant, 'preflight-idp', 'Preflight IdP',"
                " 'https://idp.example', 'cid')"
            ),
            {"tenant": "tenant-p"},
        )
        await session.commit()
        report = await collect_report(session, admin_db=session)
    assert "preflight-idp" in report["non_default_providers"]
    assert report_is_clean(report) is False


async def test_admin_domain_tables_are_read_from_admin_db(
    db: AsyncSession,
) -> None:
    """管理域表必须在管理库上查，客户端域表在客户端库上查。"""
    report = await collect_report(db)
    assert report["table_sources"]["admin_audit_event"] == "admin"
    assert report["table_sources"]["admin_user"] == "admin"
    assert report["table_sources"]["admin_page_permission"] == "admin"
    assert report["table_sources"]["agent"] == "client"
    assert report["table_sources"]["oauth_provider"] == "client"
    assert report["table_status"]["admin_audit_event"] == "already_migrated"


async def test_admin_db_without_admin_tables_is_not_clean(
    db: AsyncSession, monkeypatch, tmp_path
) -> None:
    """管理库上看不见管理域表时，不能判成"干净"。"""
    factory = _session_factory_for(tmp_path / "admin_empty.db")
    monkeypatch.setattr(tenant_preflight, "_admin_session_factory", factory)

    report = await collect_report(db)
    assert report["table_status"]["admin_audit_event"] == "table_missing"
    assert report_is_clean(report) is False
    assert "admin_audit_event" in report["missing"]


async def test_unreachable_admin_db_is_not_clean(
    db: AsyncSession, monkeypatch, tmp_path
) -> None:
    """管理库连不上时不得判干净——否则等于没查。"""
    factory = _session_factory_for(tmp_path / "no_such_dir" / "admin.db")
    monkeypatch.setattr(tenant_preflight, "_admin_session_factory", factory)

    report = await collect_report(db)
    assert report["table_status"]["admin_audit_event"] == "db_unreachable"
    assert report_is_clean(report) is False


def test_missing_target_is_not_clean() -> None:
    """查不到 ≠ 干净：缺失必须判不安全，除非显式放行。"""
    report = {
        "tables": {"agent": []},
        "binding_conflicts": [],
        "casbin_multi_domain": [],
        "role_rename_rows": 0,
        "non_default_providers": [],
        "missing": ["agent"],
    }
    assert report_is_clean(report) is False
    assert report_is_clean(report, allow_missing=True) is True


async def test_migrated_db_is_clean(migrated_db: Path) -> None:
    """库已经升到 0031（租户列已删）时，预检必须判干净。

    这是"已经单租户"，不是"没查到"——迁移的验收步骤依赖这个结论。
    """
    factory = _session_factory_for(migrated_db)
    async with factory() as session:
        report = await collect_report(session, admin_db=session)
    assert report["table_status"]["agent"] == "already_migrated"
    assert report["table_status"]["admin_audit_event"] == "already_migrated"
    assert report["check_status"]["binding_conflicts"] == "already_migrated"
    assert report["check_status"]["non_default_providers"] == "already_migrated"
    assert report["missing"] == []
    assert report_is_clean(report) is True


async def test_post_migration_shape_is_clean(
    db: AsyncSession, monkeypatch
) -> None:
    """迁移 0031 之后（列已删）必须判干净：那是"已经单租户"，不是"没查到"。"""
    original_schema = tenant_preflight._schema

    async def _fake_schema(session):
        """假装库里的租户相关列已经被迁移删掉。"""
        return _drop_tenant_columns(await original_schema(session))

    monkeypatch.setattr(tenant_preflight, "_schema", _fake_schema)

    report = await collect_report(db)
    assert report["table_status"]["agent"] == "already_migrated"
    assert report["table_status"]["admin_audit_event"] == "already_migrated"
    assert report["check_status"]["binding_conflicts"] == "already_migrated"
    assert report["check_status"]["non_default_providers"] == "already_migrated"
    assert report["missing"] == []
    assert report_is_clean(report) is True


def test_post_migration_shape_cli_exits_zero(monkeypatch) -> None:
    """迁移之后跑预检必须退出 0（Task 4 的验收步骤依赖这一点）。"""
    original_schema = tenant_preflight._schema

    async def _fake_schema(session):
        """假装库里的租户相关列已经被迁移删掉。"""
        return _drop_tenant_columns(await original_schema(session))

    monkeypatch.setattr(tenant_preflight, "_schema", _fake_schema)
    monkeypatch.setattr(sys, "argv", ["tenant_preflight"])
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 0


def test_missing_table_cli_exits_nonzero(monkeypatch, tmp_path) -> None:
    """表整个不在 → 仍判不干净、退出 1（与"列已删"要分清）。"""
    factory = _session_factory_for(tmp_path / "admin_empty.db")
    monkeypatch.setattr(tenant_preflight, "_admin_session_factory", factory)
    monkeypatch.setattr(sys, "argv", ["tenant_preflight"])
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 1


def test_cli_exits_two_when_preflight_cannot_run(monkeypatch) -> None:
    """预检跑不起来（缺驱动 / import 失败）→ 退出码 2，而不是 traceback。"""

    def _boom():
        """模拟"缺驱动"：管理库会话根本建不起来。"""
        raise ModuleNotFoundError("No module named 'aiosqlite'")

    monkeypatch.setattr(tenant_preflight, "_admin_session_factory", _boom)
    monkeypatch.setattr(sys, "argv", ["tenant_preflight"])
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 2


async def test_report_keys_are_stable(db: AsyncSession) -> None:
    """报告的五个键是下游任务（迁移 0031 / 角色改名）的契约，不能随手删。"""
    report = await collect_report(db)
    assert {
        "tables",
        "binding_conflicts",
        "casbin_multi_domain",
        "role_rename_rows",
        "non_default_providers",
    } <= set(report)
    assert isinstance(report["role_rename_rows"], int)


async def test_cli_aborts_with_exit_code_one(
    pre_migration_db: Path, monkeypatch
) -> None:
    """CLI 发现多租户数据时必须以退出码 1 中止——这是迁移的安全网。"""
    factory = _session_factory_for(pre_migration_db)
    monkeypatch.setattr(tenant_preflight, "SessionLocal", factory)
    monkeypatch.setattr(tenant_preflight, "_admin_session_factory", factory)

    async with factory() as session:
        await session.execute(
            sa.text(
                "INSERT INTO agent (code, tenant_id, name, description, system_prompt,"
                " model, base_url, api_key_cipher, temperature, max_tokens, enabled,"
                " version) VALUES ('preflight-cli', :tenant, 'cli', '', 'x', 'm',"
                " 'http://127.0.0.1:1/v1', 'x', 0.7, 2048, 1, 1)"
            ),
            {"tenant": "tenant-cli"},
        )
        await session.commit()

    assert await tenant_preflight._run() == 1


def test_cli_exits_nonzero_when_dirty(
    pre_migration_db: Path, monkeypatch
) -> None:
    """脏数据时 main() 必须以 SystemExit(1) 结束。"""
    factory = _session_factory_for(pre_migration_db)
    monkeypatch.setattr(tenant_preflight, "SessionLocal", factory)
    monkeypatch.setattr(tenant_preflight, "_admin_session_factory", factory)

    async def _seed() -> None:
        """先落一行非 default 租户数据，制造"脏库"。"""
        async with factory() as session:
            await session.execute(
                sa.text(
                    "INSERT INTO agent (code, tenant_id, name, description,"
                    " system_prompt, model, base_url, api_key_cipher, temperature,"
                    " max_tokens, enabled, version) VALUES ('preflight-cli-exit',"
                    " :tenant, 'cli', '', 'x', 'm', 'http://127.0.0.1:1/v1', 'x',"
                    " 0.7, 2048, 1, 1)"
                ),
                {"tenant": "tenant-cli-exit"},
            )
            await session.commit()

    asyncio.run(_seed())
    monkeypatch.setattr(sys, "argv", ["tenant_preflight"])
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 1
