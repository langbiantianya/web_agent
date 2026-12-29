# 阶段 0：彻底去多租户 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 全仓删除多租户：没有 `tenant_id` 列、没有 Casbin 租户域、没有 `?tenantId=` / `X-Tenant-ID` / body `tenantId`、没有权限范围下拉，内置角色 `tenant_admin` 改名为 `admin`。

**Architecture:** 先写只读预检（发现多租户数据即中止），再改模型与迁移（删列、改唯一约束、折叠 Casbin 规则、角色改名），然后逐层向上删调用（repo → core → admin_web 路由 → 客户端路由 → 前端），最后改写测试与文档。平台语义变为**单租户**：所有用户看得到全部 Agent / 工作流 / 技能 / MCP 服务器。

**Tech Stack:** Python 3.14、SQLAlchemy 2（async）、Alembic（SQLite / PostgreSQL / MySQL 三方言）、Casbin（pycasbin）、Starlette（admin-web）、SvelteKit 3 + Svelte 5 + TypeScript（admin-ui）、pytest、vitest。

**设计文档：** `docs/superpowers/specs/2026-12-27-admin-ui-usability-and-tenant-removal-design.md`（§5）

## Global Constraints

- 阶段 0 是一个**原子变更**：中间任务只要求"该任务的定向测试通过"，全量 `pytest` 在 Task 11 恢复全绿。
- **不做自动数据合并**。预检发现任何非 `default` 租户数据（或权限绑定 global/tenant 冲突）就中止，由人决定。
- 迁移 head 是 `alembic/versions/0030_conversation_active_run.py`（revision `c3f7a9b2d4e6`）；新迁移为 `0031_drop_tenant.py`。
- SQLite 迁移必须走 `render_as_batch`（`alembic/env.py:74`）；PostgreSQL / MySQL 按方言分支删约束，参考 `0013_user_oauth_conversation_owner.py:187-203` 与 `0015_retire_admin_api_keys.py:21-29`。
- 前端不新增依赖；`npm run check && npm run test && npm run build` 必须通过。
- 不提交 `git commit`，除非用户明确要求（本计划里的"提交"步骤改为"暂存并报告"）。
- 每删一个形参，都用 `grep` 找全调用点后再改；不要凭印象。

---

### Task 1: 只读预检脚本

**Files:**
- Create: `scripts/tenant_preflight.py`
- Test: `tests/test_tenant_preflight.py`

**Interfaces:**
- Produces: `async def collect_report(db: AsyncSession) -> dict[str, object]`，返回
  `{"tables": {表名: [tenant 值...]}, "binding_conflicts": [...], "casbin_multi_domain": [...], "role_rename_rows": int, "non_default_providers": [...]}`；
  `def report_is_clean(report: dict[str, object]) -> bool`；CLI 入口 `main()` 在发现问题时 `sys.exit(1)`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_tenant_preflight.py
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from scripts.tenant_preflight import collect_report, report_is_clean


async def test_clean_single_tenant(db: AsyncSession) -> None:
    report = await collect_report(db)
    assert report_is_clean(report) is True


async def test_dirty_when_two_tenants(db: AsyncSession) -> None:
    from app.repo.agent_repo import agent_repo

    # agent_repo.create 接受 Agent 表字段的 kwargs，并自己 commit。
    await agent_repo.create(
        db,
        code="preflight-a",
        tenant_id="tenant-a",
        name="a",
        system_prompt="x",
        model="m",
        base_url="http://127.0.0.1:1/v1",
        api_key_cipher="x",
        enabled=1,
    )
    report = await collect_report(db)
    assert report_is_clean(report) is False
    assert "tenant-a" in report["tables"]["agent"]
```

`db` 是 `tests/conftest.py:420` 的现有夹具（请求外的独立 `AsyncSession`）。

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_tenant_preflight.py -v`
Expected: FAIL（`ModuleNotFoundError: scripts.tenant_preflight`）

- [ ] **Step 3: 实现预检**

```python
# scripts/tenant_preflight.py
"""删除多租户前的只读预检：任何非 default 租户数据都中止迁移。"""
from __future__ import annotations

import asyncio
import sys

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.db import SessionLocal
from app.models.admin_control import (
    AdminComponentPermission,
    AdminPagePermission,
    CasbinRule,
    OAuthRoleMapping,
)
from app.models.agent import Agent
from app.models.conversation import Conversation
from app.models.conversation_owner import ConversationOwner
from app.models.mcp_server import McpServer
from app.models.oauth import OAuthProvider
from app.models.skill import Skill
from app.models.tool_call_audit import ToolCallAudit
from app.models.user import AppUser

TABLES = {
    "agent": Agent,
    "mcp_server": McpServer,
    "skill": Skill,
    "oauth_provider": OAuthProvider,
    "conversation": Conversation,
    "conversation_owner": ConversationOwner,
    "tool_call_audit": ToolCallAudit,
    "app_user": AppUser,
}


async def collect_report(db: AsyncSession) -> dict[str, object]:
    tables: dict[str, list[str]] = {}
    for name, model in TABLES.items():
        values = await db.scalars(sa.select(model.tenant_id).distinct())
        tables[name] = sorted({str(v) for v in values if v is not None})

    page_conflicts = list(
        await db.execute(
            sa.text(
                "SELECT page_code, object_name, action_name, COUNT(DISTINCT binding_scope) c "
                "FROM admin_page_permission GROUP BY 1,2,3 HAVING c > 1"
            )
        )
    )
    component_conflicts = list(
        await db.execute(
            sa.text(
                "SELECT page_code, component_code, object_name, action_name, "
                "COUNT(DISTINCT binding_scope) c FROM admin_component_permission "
                "GROUP BY 1,2,3,4 HAVING c > 1"
            )
        )
    )
    casbin_multi_domain = list(
        await db.execute(
            sa.select(CasbinRule.v0, sa.func.count(sa.distinct(CasbinRule.v2)))
            .where(CasbinRule.ptype == "g", CasbinRule.v0.like("user:%"))
            .group_by(CasbinRule.v0)
            .having(sa.func.count(sa.distinct(CasbinRule.v2)) > 1)
        )
    )
    role_rename_rows = await db.scalar(
        sa.select(sa.func.count())
        .select_from(OAuthRoleMapping)
        .where(OAuthRoleMapping.role_code == "tenant_admin")
    )
    non_default_providers = list(
        await db.scalars(
            sa.select(OAuthProvider.code).where(OAuthProvider.tenant_id != "default")
        )
    )
    return {
        "tables": tables,
        "binding_conflicts": [tuple(r) for r in page_conflicts]
        + [tuple(r) for r in component_conflicts],
        "casbin_multi_domain": [tuple(r) for r in casbin_multi_domain],
        "role_rename_rows": int(role_rename_rows or 0),
        "non_default_providers": sorted(non_default_providers),
    }


def report_is_clean(report: dict[str, object]) -> bool:
    tables = report["tables"]
    assert isinstance(tables, dict)
    for values in tables.values():
        if any(v not in {"default"} for v in values):
            return False
    return not (
        report["binding_conflicts"]
        or report["casbin_multi_domain"]
        or report["non_default_providers"]
    )


async def _run() -> int:
    async with SessionLocal() as db:
        report = await collect_report(db)
    for key, value in report.items():
        print(f"{key}: {value}")
    if not report_is_clean(report):
        print("预检未通过：存在多租户数据，迁移中止。", file=sys.stderr)
        return 1
    print("预检通过：可以执行 0031_drop_tenant。")
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(_run()))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: 运行确认通过**

Run: `pytest tests/test_tenant_preflight.py -v`
Expected: PASS（2 passed）

- [ ] **Step 5: 对本地库跑一次预检并记录输出**

Run: `conda run -n web_agent python -m scripts.tenant_preflight`
Expected: 退出码 0（本地库只有 `default`）。把输出贴进任务报告。

---

### Task 2: Casbin 去域（模型 + 服务）

> **中间态提示（实现时已知并接受）**：本任务改完代码、Task 4 的迁移还没落地时，
> 库里 `casbin_rule` 仍是旧列位（p 行 v0=sub, v1=dom, v2=obj, v3=act），
> 新代码按新列位解析，pycasbin 硬校验行宽 → `can()` 会**抛异常**
> `RuntimeError("invalid policy size")`，不是"读错"。这是计划内中间态，
> Task 4 的迁移 0031 落地即恢复；**上线顺序必须先迁移、再发新版管理端**。
> 迁移里的折叠 SQL 以新列位为准：p 行 `SET v1 = v2, v2 = v3, v3 = NULL`，g 行 `SET v2 = NULL`。

**Files:**
- Modify: `app/core/admin_authz.py:15-30`（`CASBIN_MODEL`）、`:32-36`（删 `ROLE_DOMAIN`）、`:39-58`（`DEFAULT_POLICIES`）、`:60-74`（`DEFAULT_ROLE_INHERITANCE`）、`:85-96`（去掉 `add_named_domain_matching_func`）、`:138-155`（`can`）、`:157-193`（`replace_user_roles`）、`:206-224`（`role_rows`）、`:226-241`（`role_permissions`）、`:243-269`（`list_policies`）、`:271-302`（`seed_defaults`）
- Modify: `services/admin_web/access_policy.py:10,23,48-57,243`（删 `ROLE_DOMAIN` 再导出、删 `cross_tenant.*`）
- Modify: `services/admin_web/rbac.py`
- Test: `tests/test_admin_role_inheritance_runtime.py`、`tests/test_admin_api_roles.py`

**Interfaces:**
- Produces:
  - `CASBIN_MODEL`：`r = sub, obj, act` / `p = sub, obj, act` / `g = _, _` / `m = g(r.sub, p.sub) && (p.obj == "*" || keyMatch2(r.obj, p.obj)) && (p.act == "*" || r.act == p.act)`
  - `async def can(db, *, user_id: str, object_name: str, action: str) -> bool`（无 `tenant_id`）
  - `async def replace_user_roles(db, *, user_id: str, role_codes: list[str]) -> None`
  - `async def role_rows(db, *, user_id: str) -> list[RoleMappingRow]`（`RoleMappingRow` 去掉 `domain` 字段）
  - `async def role_permissions(db, *, role_code: str) -> list[tuple[str, str]]`
  - `async def list_policies(db) -> list[CasbinRule]`
  - `DEFAULT_POLICIES` 三元组 `(sub, obj, act)`；角色名 `role:admin`（见 Task 3）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_admin_role_inheritance_runtime.py 追加
async def test_can_without_tenant(db) -> None:
    from app.core.admin_authz import casbin_service

    await casbin_service.seed_defaults(db)
    await casbin_service.replace_user_roles(db, user_id="u1", role_codes=["viewer"])

    assert await casbin_service.can(db, user_id="u1", object_name="agent", action="read") is True
    assert await casbin_service.can(db, user_id="u1", object_name="agent", action="write") is False
```

（`db` 是 `tests/conftest.py:420` 的夹具；`seed_defaults` 只在 `casbin_rule` 为空时播种，`_isolate_module_db` 已保证每个模块开始时清表。）

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_admin_role_inheritance_runtime.py -v`
Expected: FAIL（`can() got an unexpected keyword argument` 或仍要求 `tenant_id`）

- [ ] **Step 3: 改模型与服务**

把 `CASBIN_MODEL` 换成：

```python
CASBIN_MODEL = """
[request_definition]
r = sub, obj, act

[policy_definition]
p = sub, obj, act

[role_definition]
g = _, _

[policy_effect]
e = some(where (p.eft == allow))

[matchers]
m = g(r.sub, p.sub) && (p.obj == "*" || keyMatch2(r.obj, p.obj)) && (p.act == "*" || r.act == p.act)
"""
```

- 删除 `ROLE_DOMAIN` 常量与 `self._enforcer.add_named_domain_matching_func("g", key_match2)`。
- `DEFAULT_POLICIES` 每条去掉第二个元素 `"tenant:*"`，例如 `("role:viewer", "admin", "read")`。
- `DEFAULT_ROLE_INHERITANCE` 保持 `(child, parent)` 二元组不变。
- `can()` 改为单次判定：

```python
async def can(
    self, db: AsyncSession, *, user_id: str, object_name: str, action: str
) -> bool:
    await self.refresh(db)
    return bool(self._enforcer.enforce(f"user:{user_id}", object_name, action))
```

- `replace_user_roles`：删 `tenant_id` 形参，删除条件里 `CasbinRule.v2 == domain`，写入 `CasbinRule(ptype="g", v0=subject, v1=f"role:{role}")`。
- `role_rows`：删 `tenant_id` 形参与 `v2` 过滤；`RoleMappingRow` 只留 `role`。
- `role_permissions`：删 `tenant_id` 形参与 `v1` 域过滤，取 `(row.v1, row.v2)`。
- `list_policies`：删 `tenant_id` 形参与域过滤，返回全部规则。
- `seed_defaults`：`p` 行写 `v0, v1, v2`；`g` 行写 `v0=f"role:{child}", v1=f"role:{parent}"`。
- `services/admin_web/access_policy.py`：删 `ROLE_DOMAIN` 导入与再导出；`KNOWN_PERMISSIONS` 删 `cross_tenant.read` / `cross_tenant.manage`，`PLATFORM_ONLY_PERMISSIONS` 同步删。

- [ ] **Step 4: 找全调用点并更新**

Run: `grep -rn "casbin_service\.\(can\|replace_user_roles\|role_rows\|role_permissions\|list_policies\)\|ROLE_DOMAIN\|permission_binding_scope" app services tests`
逐个把 `tenant_id=` / `domain` 实参删掉。

- [ ] **Step 5: 运行定向测试**

Run: `pytest tests/test_admin_role_inheritance_runtime.py tests/test_admin_api_roles.py -v`
Expected: PASS（`test_admin_api_roles.py:144` 断言 `domains == ["tenant:*"]` 需改为断言无域字段——在 Task 3 一并改）

---

### Task 3: 内置角色改名 `tenant_admin` → `admin`

**Files:**
- Modify: `app/core/admin_authz.py:39-74`（`DEFAULT_POLICIES`、`DEFAULT_ROLE_INHERITANCE`）
- Modify: `services/admin_web/access_policy.py:23`（`BUILTIN_ROLES`）
- Modify: `services/admin_ui/src/lib/i18n.ts`（角色相关文案，若有）
- Test: `tests/test_admin_api_roles.py:144`、`tests/test_user_oauth.py`

**Interfaces:**
- Produces: 内置角色集合 `{"viewer", "operator", "admin"}`；`DEFAULT_ROLE_INHERITANCE` 为 `("operator","viewer")`、`("admin","operator")`、`("admin","viewer")`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_admin_api_roles.py 追加
async def test_builtin_roles_have_no_tenant_name(admin_client) -> None:
    resp = await admin_client.get("/admin/api/access/roles")
    assert resp.status_code == 200
    codes = {item["code"] for item in resp.json()["items"]}
    assert "admin" in codes
    assert "tenant_admin" not in codes
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_admin_api_roles.py -v`
Expected: FAIL（角色列表里仍是 `tenant_admin`）

- [ ] **Step 3: 改常量与映射校验**

- `DEFAULT_POLICIES` / `DEFAULT_ROLE_INHERITANCE` / `BUILTIN_ROLES` 里 `tenant_admin` → `admin`。
- `services/admin_web/routes/api_access_roles_write.py` 与 `api_access_mappings.py` 中对内置角色的白名单校验同步改名。
- Run: `grep -rn "tenant_admin" app services tests services/admin_ui/src` —— 除迁移文件外应无残留。

- [ ] **Step 4: 运行定向测试**

Run: `pytest tests/test_admin_api_roles.py tests/test_user_oauth.py -v`
Expected: PASS（存量库的角色改名由 Task 4 的迁移完成，测试库由夹具按新常量播种）

---

### Task 4: 迁移 0031（删列、改约束、折叠 Casbin、角色改名）

**Files:**
- Create: `alembic/versions/0031_drop_tenant.py`
- Modify: `app/models/agent.py:16-18,80`、`app/models/mcp_server.py:34-36,96`、`app/models/skill.py:34-36,72,74`、`app/models/oauth.py:21,69-70,84`、`app/models/conversation.py:33-35,73-81`、`app/models/conversation_owner.py:38`、`app/models/tool_call_audit.py:31,67`、`app/models/user.py:21,39-42`、`app/models/admin_user.py:21,51`、`app/models/admin_control.py:11-13,311-338,345-379,425,441-445`
- Test: `tests/test_migrations.py`

**Interfaces:**
- Consumes: Task 1 的预检结论（干净）。
- Produces: 数据库中不再有 `tenant_id` / `binding_scope` 列；`casbin_rule` 只存 `(ptype, v0, v1, v2)` 三元语义（`p` 用 v0/v1/v2，`g` 用 v0/v1）；角色名 `admin`。

- [ ] **Step 1: 写迁移**

> **执行环境事实（实现前必读）**：生产是**一个库、两个账号**——管理账号
> `ADMIN_DATABASE_URL` 跑 `alembic upgrade head`（`scripts/admin_entrypoint.py:57-65,256-261`），
> 客户端账号 `DATABASE_URL` 只有客户端域表的 DML（`deploy/README.md:154-158`）。
> 管理域表（`admin_*` / `super_admin_*` / `casbin_rule` / `oauth_role_mapping` /
> `authz_policy_version` / `tool_setting`）在**同一个库里**，客户端账号读不到。
> 因此：
> 1. 迁移跑在管理账号上，同库部署时**两个域的表都能改**；
> 2. 迁移必须**容忍目标库里没有某些表**（分库部署时目标库只有其中一半的表），
>    逐表判断存在性再操作，不存在就跳过；
> 3. 预检脚本（Task 1）已改为双库扫描，跑迁移前它必须先跑过并给出"干净"结论。

```python
# alembic/versions/0031_drop_tenant.py
"""彻底删除多租户：删 tenant_id / binding_scope 列，改唯一约束，折叠 Casbin 域，角色改名。

分库部署时目标库可能只有其中一半的表，所以每一步都先判断表/列是否存在，
不存在就跳过——同一个迁移在客户端库和管理端库都能跑。

Revision ID: d1f0a7c93b52
Revises: c3f7a9b2d4e6
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d1f0a7c93b52"
down_revision = "c3f7a9b2d4e6"
branch_labels = None
depends_on = None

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
)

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


def _has_table(conn, name: str) -> bool:
    """目标库里有没有这张表（分库部署时可能只有一半）。"""
    return bool(
        conn.execute(
            sa.text("SELECT 1 FROM information_schema.tables WHERE table_name = :name"),
            {"name": name},
        ).first()
    )


def _has_column(conn, table: str, column: str) -> bool:
    """目标表里有没有这一列。"""
    return bool(
        conn.execute(
            sa.text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = :table AND column_name = :column"
            ),
            {"table": table, "column": column},
        ).first()
    )


def _preflight(conn) -> None:
    """多租户数据一律中止，不做自动合并。"""
    for table in TENANT_TABLES:
        if not _has_table(conn, table):
            continue
        rows = conn.execute(
            sa.text(f"SELECT DISTINCT tenant_id FROM {table}")  # noqa: S608 - 固定表名清单
        ).scalars().all()
        bad = [r for r in rows if r is not None and r != "default"]
        if bad:
            raise RuntimeError(f"预检失败：{table} 存在非 default 租户 {bad}，迁移中止")
    if not _has_table(conn, "admin_page_permission"):
        return
    conflicts = conn.execute(
        sa.text(
            "SELECT page_code, object_name, action_name FROM admin_page_permission "
            "GROUP BY 1,2,3 HAVING COUNT(DISTINCT binding_scope) > 1"
        )
    ).all()
    if conflicts:
        raise RuntimeError(f"预检失败：admin_page_permission 存在 global/tenant 冲突 {conflicts}")


def upgrade() -> None:
    conn = op.get_bind()
    _preflight(conn)

    # 1) Casbin：折叠域 + 角色改名 + 去重
    # 旧列位：p 行 v0=sub, v1=dom, v2=obj, v3=act；g 行 v0=sub, v1=role, v2=dom
    # 新列位：p 行 v0=sub, v1=obj, v2=act；g 行 v0=sub, v1=role
    if _has_table(conn, "casbin_rule"):
        conn.execute(sa.text("UPDATE casbin_rule SET v0 = 'role:admin' WHERE v0 = 'role:tenant_admin'"))
        conn.execute(sa.text("UPDATE casbin_rule SET v1 = 'role:admin' WHERE v1 = 'role:tenant_admin'"))
        conn.execute(
            sa.text(
                "UPDATE casbin_rule SET v1 = v2, v2 = v3, v3 = NULL, v4 = NULL, v5 = NULL "
                "WHERE ptype = 'p'"
            )
        )
        conn.execute(sa.text("UPDATE casbin_rule SET v2 = NULL, v3 = NULL, v4 = NULL, v5 = NULL WHERE ptype = 'g'"))
        conn.execute(
            sa.text(
                "DELETE FROM casbin_rule WHERE id NOT IN ("
                "SELECT MIN(id) FROM casbin_rule GROUP BY ptype, v0, v1, v2, v3, v4, v5)"
            )
        )
    if _has_table(conn, "oauth_role_mapping"):
        conn.execute(
            sa.text("UPDATE oauth_role_mapping SET role_code = 'admin' WHERE role_code = 'tenant_admin'")
        )
    if _has_table(conn, "authz_policy_version"):
        conn.execute(sa.text("UPDATE authz_policy_version SET version = version + 1 WHERE id = 1"))

    # 2) 权限绑定：删 scope 列与冲突行
    if _has_table(conn, "admin_page_permission"):
        conn.execute(sa.text("DELETE FROM admin_page_permission WHERE binding_scope <> 'global'"))
    if _has_table(conn, "admin_component_permission"):
        conn.execute(sa.text("DELETE FROM admin_component_permission WHERE binding_scope <> 'global'"))

    # 3) 删索引、约束、列（表不存在就跳过）
    for table, index in TENANT_INDEXES:
        if _has_table(conn, table):
            op.drop_index(index, table_name=table)
    if _has_table(conn, "admin_page_permission"):
        with op.batch_alter_table("admin_page_permission") as batch:
            batch.drop_constraint("uq_admin_page_permission", type_="unique")
            batch.drop_column("binding_scope")
            batch.drop_column("tenant_id")
            batch.create_unique_constraint(
                "uq_admin_page_permission", ["page_code", "object_name", "action_name"]
            )
    if _has_table(conn, "admin_component_permission"):
        with op.batch_alter_table("admin_component_permission") as batch:
            batch.drop_constraint("uq_admin_component_permission", type_="unique")
            batch.drop_column("binding_scope")
            batch.drop_column("tenant_id")
            batch.create_unique_constraint(
                "uq_admin_component_permission",
                ["page_code", "component_code", "object_name", "action_name"],
            )
    for table in TENANT_TABLES:
        if _has_table(conn, table) and _has_column(conn, table, "tenant_id"):
            with op.batch_alter_table(table) as batch:
                batch.drop_column("tenant_id")

    # 4) 唯一约束改单列
    if _has_table(conn, "app_user"):
        with op.batch_alter_table("app_user") as batch:
            batch.drop_constraint("uq_app_user_tenant_username", type_="unique")
            batch.drop_constraint("uq_app_user_tenant_phone", type_="unique")
            batch.drop_constraint("uq_app_user_tenant_email", type_="unique")
            batch.create_unique_constraint("uq_app_user_username", ["username"])
            batch.create_unique_constraint("uq_app_user_phone", ["phone"])
            batch.create_unique_constraint("uq_app_user_email", ["email"])
    if _has_table(conn, "skill"):
        with op.batch_alter_table("skill") as batch:
            batch.drop_constraint("uq_skill_tenant_code", type_="unique")
            batch.create_unique_constraint("uq_skill_code", ["code"])
    if _has_table(conn, "oauth_provider"):
        with op.batch_alter_table("oauth_provider") as batch:
            batch.drop_constraint("uq_oauth_provider_tenant_code", type_="unique")
            batch.create_unique_constraint("uq_oauth_provider_code", ["code"])
    if _has_table(conn, "conversation"):
        with op.batch_alter_table("conversation") as batch:
            batch.drop_constraint("uq_conversation_tenant_session", type_="unique")
            batch.create_unique_constraint("uq_conversation_session_id", ["session_id"])


def downgrade() -> None:
    """只重建结构；数据不可恢复。"""
    raise NotImplementedError("0031 不可逆：tenant 数据已删除，请从备份恢复")
```

- [ ] **Step 2: 改模型，与迁移对齐**

逐个文件删 `tenant_id` 列、`binding_scope` 列、`permission_binding_scope()`、所有 `idx_*_tenant*` 索引；
唯一约束改成迁移里的新名字。`app/models/admin_control.py` 的
`AdminPagePermission` / `AdminComponentPermission` 删掉 `tenant_id` 与 `binding_scope`，
`AdminAuditEvent` 删 `tenant_id`。

- [ ] **Step 3: 跑迁移测试**

Run: `pytest tests/test_migrations.py -v`
Expected: PASS（升级到 head；若有"迁移后模型与库一致"的断言，必须通过）

- [ ] **Step 4: 三方言验证**

Run（各跑一次，记录输出）：
- `pytest tests/test_migrations.py tests/test_postgres_compat.py -v`
- `pytest tests/test_mysql_schema_compat.py -v`
- `conda run -n web_agent python -m scripts.tenant_preflight`（升级前）→ `alembic upgrade head`
  → 再跑一次预检：应输出"已确认单租户结构（相关列已不存在）"并退出 **0**
  （迁移前若库为空表/缺表，预检会退出 1，这是预期行为；只有 `--allow-missing` 才放行）

Expected: 全部通过；MySQL 不报行大小超限。

---

### Task 5: repo 层去 tenant 参数

**Files:**
- Modify: `app/repo/agent_repo.py`、`app/repo/mcp_repo.py`、`app/repo/skill_repo.py`、`app/repo/oauth_provider_repo.py`、`app/repo/conversation_repo.py`、`app/repo/run_repo.py`、`app/repo/tool_audit_repo.py`
- Test: `tests/test_skill_repo.py`、`tests/test_mcp_api.py`、`tests/test_tool_audit.py`

**Interfaces:**
- Produces（只删 `tenant_id` 形参与对应的 `where` 条件，**其余形参保持原样**；括号里是现有方法名）:
  - `agent_repo`：`get_by_code`、`list`、`count`、`update`、`delete`、`llm_endpoint_binding_map`、`skill_binding_map`、`tool_binding_map`；`create(db, **kwargs)` 不再接受 `tenant_id`
  - `mcp_server_repo`：`get_by_code`、`list`、`count`、`update`、`delete`、`agents_using`、`map_by_id`、`list_all`
  - `skill_repo`：`get_by_code`、`list`、`count`、`list_by_codes`、`update`、`soft_delete`、`restore`、`count_agents_using`
  - `oauth_provider_repo`：`get`、`list`、`create`
  - `conversation_repo` / `run_repo`：去掉 `tenant_id` 形参与对应 `where` 条件；`get_by_session_in_tenant` 改名为 `get_by_session`
  - `tool_audit_repo`：`audit_filters(...)` 去掉 `tenant_id`；`get_for_tenant` 改名为 `get`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_skill_repo.py 追加
import inspect


def test_repo_signatures_have_no_tenant() -> None:
    """删列之后，仓储层不允许再有 tenant_id 形参。"""
    from app.repo.agent_repo import agent_repo
    from app.repo.mcp_repo import mcp_server_repo
    from app.repo.oauth_provider_repo import oauth_provider_repo
    from app.repo.skill_repo import skill_repo

    checked = (
        (agent_repo, ("get_by_code", "list", "count", "update", "delete")),
        (mcp_server_repo, ("get_by_code", "list", "count", "update", "delete", "agents_using", "map_by_id", "list_all")),
        (skill_repo, ("get_by_code", "list", "count", "list_by_codes", "update", "soft_delete", "restore", "count_agents_using")),
        (oauth_provider_repo, ("get", "list", "create")),
    )
    for repo, methods in checked:
        for name in methods:
            params = inspect.signature(getattr(repo, name)).parameters
            assert "tenant_id" not in params, f"{type(repo).__name__}.{name} 仍有 tenant_id"
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_skill_repo.py -v`
Expected: FAIL（`AgentRepo.get_by_code 仍有 tenant_id`）

- [ ] **Step 3: 逐文件改签名与查询**

对每个 repo：删 `tenant_id` 形参、删 `if tenant_id is not None: stmt = stmt.where(...)` 分支、
删 `create()` 里的 `tenant_id=` 赋值。**先**用下面命令列出全部调用点再改：

Run: `grep -rn "tenant_id" app/repo app/core app/api services tests --include=*.py`

- [ ] **Step 4: 运行定向测试**

Run: `pytest tests/test_skill_repo.py tests/test_mcp_api.py tests/test_tool_audit.py -v`
Expected: PASS

---

### Task 6: 管理端去租户（core + admin_web）

**Files:**
- Modify: `app/core/admin_access.py:61-126`（删 `TENANT_ID_RE`、`TenantScopeError`、`default_tenant`、`resolve_tenant_scope`）、`:129-184`（删回落分支）、`:198-206`（`can` 调用去 `tenant_id`）、`:272-280`（`__all__`）
- Modify: `app/api/admin_deps.py:69-92,119-144`（删 `X-Tenant-ID`）
- Modify: `services/admin_web/common.py:24-25,212-220,290`、`api_support.py:23,30,189-210`、`access_api.py:19-21,88-106,127-134,153-169,181-260`、`access_workspace.py:15,36,56-82,200-207,247,274`、`access_tree.py:89-164`、`access_binding_tree.py:37-152`、`audit.py`、`deletion.py:49,79,229-259`、`registry.py:412,419-420,440,447-448`
- Modify: `services/admin_web/routes/*.py`（`api.py:48`、`api_agents*.py`、`api_mcp*.py`、`api_skills.py`、`api_tools.py`、`api_llm*.py`、`api_workflows.py`、`api_audit.py`、`api_oauth_providers.py`、`api_access*.py`、`api_undo.py`、`api_preferences.py`、`auth.py`）
- Test: `tests/test_admin_api_access.py`、`tests/test_admin_api_access_workspace.py`、`tests/test_api_admin_auth.py`、`tests/test_review_i13_i19.py`、`tests/test_admin_undo_ownership.py`

**Interfaces:**
- Produces: 管理端 API 不再接受 `?tenantId=`、`X-Tenant-ID`、body `tenantId`；`/admin/api/session` 的 `principal` 不含 `tenantId`；access 工作区 payload 不含 `tenantOptions` / `scope`；`saveAccessBindings` 只接受 `{pages, components}`；审计写入不带 `tenant_id`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_admin_api_access_workspace.py 追加
async def test_workspace_payload_has_no_tenant(admin_client) -> None:
    resp = await admin_client.get("/admin/api/access/workspace")
    assert resp.status_code == 200
    body = resp.json()
    assert "tenantOptions" not in body
    for binding in body["bindings"]["pages"]:
        assert "tenantId" not in binding


async def test_tenant_query_param_is_ignored(admin_client) -> None:
    resp = await admin_client.get("/admin/api/agents", params={"tenantId": "acme"})
    assert resp.status_code == 200
```

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_admin_api_access_workspace.py -v`
Expected: FAIL（payload 仍含 `tenantOptions`）

- [ ] **Step 3: 删 core 判定与回落**

`app/core/admin_access.py`：
- 删 `TENANT_ID_RE`、`TenantScopeError`、`default_tenant`、`resolve_tenant_scope` 与模块文档里"租户范围"一节。
- `_effective_page_permissions(db, *, page_code)` / `_effective_component_permissions(db, *, page_code, component_code)`：去掉 `tenant_id` 形参，只查全表（列已删）。
- `_permissions_allow` 调 `casbin_service.can(db, user_id=..., object_name=..., action=...)`。
- `can_access_page` / `can_show_component` 去掉 `principal.tenant_id` 传参。
- `__all__` 去掉 `TENANT_ID_RE`、`TenantScopeError`、`default_tenant`、`resolve_tenant_scope`。

- [ ] **Step 4: 删 admin_web 的租户入口**

- `services/admin_web/api_support.py`：删 `tenant_of()` 与 `TenantScopeError` 导入；各路由删 `tenant_id = tenant_of(principal, request)` 及其传参。
- `services/admin_web/access_api.py`：删 `resolve_tenant`、`available_tenants`、`role_exists_for_tenant` 的 `tenant_id` 形参、`cross_tenant` 审计对象名。
- `access_workspace.py` / `access_tree.py` / `access_binding_tree.py`：删 scope 聚合与 `tenantOptions`；`save_binding_tree(db, principal, pages, components)`。
- `audit.py`：写审计去掉 `tenant_id=`；`deletion.py`：快照去掉 `tenant_id` 与 `snapshot_tenant_mismatch` 校验。
- `app/api/admin_deps.py`：删 `X-Tenant-ID` 读取与校验。
- Run: `grep -rn "tenant" services/admin_web app/api/admin_deps.py app/core/admin_access.py --include=*.py` → 只允许注释里出现"已删除多租户"的说明。

- [ ] **Step 5: 运行定向测试**

Run: `pytest tests/test_admin_api_access.py tests/test_admin_api_access_workspace.py tests/test_api_admin_auth.py tests/test_review_i13_i19.py tests/test_admin_undo_ownership.py -v`
Expected: 断言租户行为的用例 FAIL（Task 10 统一改写）；其余 PASS。

---

### Task 7: 客户端去租户

**Files:**
- Modify: `app/api/routes/catalog.py`、`conversation.py`、`run.py`、`tool.py`、`selfcheck.py`、`auth.py`
- Modify: `app/core/user_accounts.py`、`app/core/user_auth.py`、`app/core/admin_auth.py:171,221`
- Modify: `app/schemas/mcp.py:88`、`app/schemas/skill.py:20,48`、`app/schemas/tool_audit.py:17`
- Test: `tests/test_catalog_tenant_isolation.py`（改写）、`tests/test_user_oauth.py`、`tests/test_selfcheck_api.py`

**Interfaces:**
- Produces: 客户端接口不再按 `user.tenant_id` 过滤；`AppUser` 注册不再写 `tenant_id`；`/api/catalog` 返回全部启用 Agent。

- [ ] **Step 1: 改写隔离测试为单租户语义**

```python
# tests/test_catalog_tenant_isolation.py 全文替换
"""单租户语义：目录列出全部启用 Agent；不存在的 agent_code 仍 404。"""

async def test_catalog_lists_all_enabled_agents(app, seeded) -> None:
    _, agent_a, agent_b = seeded
    client = await _client_for(app, "catalog-user-a")
    try:
        resp = await client.get("/api/catalog")
        assert resp.status_code == 200, resp.text
        codes = {item["code"] for item in resp.json()["agents"]}
        assert {agent_a, agent_b} <= codes
    finally:
        await client.aclose()


async def test_conversation_rejects_unknown_agent(app, seeded) -> None:
    client = await _client_for(app, "catalog-user-a2")
    try:
        resp = await client.post("/api/conversations", json={"agent_code": "does-not-exist"})
        assert resp.status_code == 404, resp.text
    finally:
        await client.aclose()
```

（`seeded` 夹具去掉 `tenant_id=` 实参；`_client_for` 去掉 `tenant_id` 形参。）

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_catalog_tenant_isolation.py -v`
Expected: FAIL（`agent_repo.create()` 不再接受 `tenant_id`）

- [ ] **Step 3: 删客户端租户过滤**

- `app/api/routes/catalog.py:43`、`conversation.py:99-254`、`run.py:63-387`、`tool.py:57-59`、`selfcheck.py:201-203,480`：删 `tenant_id = user.tenant_id` 与传参。
- `app/core/user_accounts.py:75,88,105,114`：注册不再写 `tenant_id`。
- `app/api/routes/auth.py:114,128`：`oauth_provider_repo.list(db, enabled_only=...)`（不再传租户）。
- `app/schemas/*.py`：删 `tenant_id` 默认字段。
- `app/core/admin_auth.py:171,221`：`AdminPrincipal` 去掉 `tenant_id`（超管为 `None` 的分支一并删）。

- [ ] **Step 4: 运行定向测试**

Run: `pytest tests/test_catalog_tenant_isolation.py tests/test_user_oauth.py tests/test_selfcheck_api.py -v`
Expected: PASS

---

### Task 8: 标签类参数改单值

**Files:**
- Modify: `app/core/tool_gates.py:137-147`、`app/core/mcp/oauth.py:44,46,174,216`、`app/core/ticket.py:41,62`、`app/core/tools.py:814-1011`、`app/core/agent_runner.py:645,913`、`app/core/tool_audit.py:166,215`、`app/core/studio.py:431-479`、`app/core/code_exec.py:160`、`app/core/skill_exec.py:356`、`app/core/mcp/catalog.py:109`
- Modify: `services/dispatcher/quota.py`、`services/studio/`、`services/sandbox/protocol.py`（tenant 配额/成本标签）
- Test: `tests/test_tool_policy.py`、`tests/test_mcp_oauth.py`、`tests/test_crypto_ticket.py`、`tests/test_dispatcher_quota.py`、`tests/test_studio_isolated.py`

**Interfaces:**
- Produces: 进程级闸门键从 `(tenant, tool)` 改为 `tool`；MCP OAuth 锁键从 `(tenant, code)` 改为 `code`；ticket payload 不含 `tenant`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_crypto_ticket.py 追加
def test_ticket_payload_has_no_tenant() -> None:
    from app.core.ticket import issue_ticket, verify_ticket

    token, _ttl = issue_ticket(user_id="u1", run_id=1)
    payload = verify_ticket(token, run_id=1)
    assert "tenant" not in payload
```

（`app/core/ticket.py:20` 的 `issue_ticket(*, user_id, tenant_id, run_id, ttl=None)` 去掉 `tenant_id`；
`:62` 的 `if not payload.get("uid") or not payload.get("tenant")` 改成只校验 `uid`。）

- [ ] **Step 2: 运行确认失败**

Run: `pytest tests/test_crypto_ticket.py -v`
Expected: FAIL（payload 仍含 `tenant`）

- [ ] **Step 3: 改键与标签**

- `tool_gates.py`：闸门字典键改 `tool`。
- `mcp/oauth.py`：锁键改 `code`；`server.tenant_id or "default"` 改为直接用 `server.code`。
- `ticket.py`：payload 删 `tenant` 字段，`run.py:382` 的核验同步删。
- `services/dispatcher/quota.py`、`services/studio/`、`services/sandbox/protocol.py`：把 tenant 标签参数删掉，配额按单租户累计。
- Run: `grep -rn "tenant" app/core services/dispatcher services/studio services/sandbox --include=*.py` → 无残留。

- [ ] **Step 4: 运行定向测试**

Run: `pytest tests/test_tool_policy.py tests/test_mcp_oauth.py tests/test_crypto_ticket.py tests/test_dispatcher_quota.py -v`
Expected: PASS（`tests/test_mcp_oauth.py:70,285` 断言 `tenant_id == "default"` 与响应字段需在 Task 10 删除）

---

### Task 9: 前端去租户

**Files:**
- Modify: `services/admin_ui/src/lib/types.ts:8,418-420,468-471,478,496,506`
- Modify: `services/admin_ui/src/lib/api.ts:693-710`
- Modify: `services/admin_ui/src/lib/i18n.ts`（`common.tenant`、`access.workspace.bindings.tenantHint`、`common.globalScope`、"使用组织身份登录"）
- Modify: `services/admin_ui/src/lib/access-tree.ts:303-323`
- Modify: `services/admin_ui/src/routes/access/+page.svelte:43,82-95,154-168,198-207,233,477-494`
- Test: `services/admin_ui/tests/access-tree.test.ts`、`services/admin_ui/tests/i18n.test.ts`

**Interfaces:**
- Produces: `saveAccessBindings({ pages, components })`（无 `tenantId`）；`selectionFromBindings(tree, pageBindings, componentBindings)`（无 `scope`）；`AdminPrincipal` 无 `tenantId`；`AccessWorkspacePayload` 无 `tenantOptions`；权限页「所需权限」标签没有范围下拉。

- [ ] **Step 1: 写失败测试**

```ts
// services/admin_ui/tests/access-tree.test.ts 追加
import { describe, expect, it } from 'vitest';
import { selectionFromBindings } from '../src/lib/access-tree';

describe('单租户绑定', () => {
	it('不传 scope 也能取到全局绑定', () => {
		const tree = { pages: [{ code: 'agents', components: [] }] } as never;
		const selection = selectionFromBindings(tree, [{ pageCode: 'agents', permissions: ['agent.read'] }] as never, [] as never);
		expect(selection).toBeDefined();
	});
});
```

（`selectionFromBindings` 的现有签名以 `src/lib/access-tree.ts` 为准，按实际参数顺序调整调用。）

- [ ] **Step 2: 运行确认失败**

Run: `cd services/admin_ui && npm run test -- access-tree`
Expected: FAIL（第三参数 `scope` 仍必需 / 类型不匹配）

- [ ] **Step 3: 改前端**

- `types.ts`：删 `tenantId`、`tenantOptions`、`scope` 字段与"某个租户范围下的权限绑定"注释。
- `api.ts`：`saveAccessBindings` 去掉 `tenantId` 字段与"租户范围"注释。
- `i18n.ts`：删 `common.tenant`、`common.globalScope`、`access.workspace.bindings.tenantHint` 三个 key（中英各一处）及其类型联合里的条目；把登录页"使用组织身份登录，角色由 OAuth claims 同步"改为不提组织的文案。
- `access-tree.ts`：`selectionFromBindings` 去掉 `scope` 形参，直接用全部绑定。
- `access/+page.svelte`：删 `bindingScope` / `scopeOptions` / `defaultScope` / `changeScope` 状态与函数、范围下拉的 `<select>` 块、`tenantHint` 提示；`saveBindings()` 改为 `saveAccessBindings({ pages: body.pages, components: body.components })`；`$effect` 里删 scope 相关重置。
- Run: `cd services/admin_ui && grep -rn "tenant\|租户\|globalScope" src tests` → 无残留。

- [ ] **Step 4: 运行前端校验**

Run: `cd services/admin_ui && npm run check && npm run test && npm run build`
Expected: 全部通过

---

### Task 10: 改写测试

**Files:**
- Modify: `tests/conftest.py:162,229,239,248,260,276,293`（夹具去 `tenant_id`、删 `X-Tenant-ID` 头）
- Modify: `tests/test_admin_api_access.py`、`test_admin_api_access_workspace.py`、`test_review_i13_i19.py`、`test_api_admin_auth.py`、`test_admin_undo_ownership.py`、`test_mcp_oauth.py`、`test_user_oauth.py`、`test_admin_api_roles.py`、`test_admin_role_inheritance_runtime.py`、`test_crypto_ticket.py`、`test_conversation_owner_tools.py`、`test_db_concurrency.py`、`test_selfcheck_api.py`、`test_selfcheck_studio.py`、`test_studio_isolated.py`、`test_dispatcher_quota.py`、`test_tool_policy.py`、`test_admin_web.py`、`test_oauth_login_guard.py`、`test_conversation_owner_migration.py`

**Interfaces:**
- Consumes: Task 2–9 的新签名。
- Produces: 全量 `pytest` 绿。

- [ ] **Step 1: 列出所有失败的租户断言**

Run: `pytest -q 2>&1 | tail -50`
Expected: 失败集中在上面列出的文件。

- [ ] **Step 2: 逐个改写**

规则：
- 断言"跨租户不可见 / 越权 403 / 非法租户 400"的用例**删除**（能力已不存在），不留空壳。
- 断言"响应含 tenantId / tenant_id / scope / domains"的用例改为断言**不含**这些字段。
- 夹具里 `tenant_id=` 实参、`client.headers["X-Tenant-ID"]` 全部删除。
- `tests/test_review_i13_i19.py` 里 I13（租户解析统一）整节删除，保留 I14–I19。

- [ ] **Step 3: 跑全量**

Run: `pytest -q`
Expected: 全绿。若有与租户无关的既有失败，记录到任务报告里，不要顺手改。

---

### Task 11: 文档与收尾

**Files:**
- Modify: `services/admin_ui/README.md`、`services/admin_web/README.md`、`app/README.md`、`app/core/README.md`、`docs/design/TODO.md`、`app/design/v4.14-agent-workflow-and-permission-tree.md`
- Modify: `docs/superpowers/specs/2026-12-27-admin-ui-usability-and-tenant-removal-design.md`（若实现与设计有偏差）

**Interfaces:**
- Produces: 文档与代码一致；发布说明包含单租户语义变化。

- [ ] **Step 1: 清掉文档里的租户描述**

Run: `grep -rn "租户\|tenant" --include=*.md app services docs | grep -v archive | grep -v superpowers`
逐条改写：角色域、租户覆盖、`?tenantId=`、`X-Tenant-ID`、`tenant_admin` 角色名。

- [ ] **Step 2: 写发布说明**

在 `docs/` 下新增一段（或写进 `docs/design/README.md` 的版本记录）：

> 平台自本版本起为单租户：所有用户可见全部 Agent / 工作流 / 技能 / MCP 服务器；
> 管理端不再接受 `?tenantId=` / `X-Tenant-ID`；内置角色 `tenant_admin` 更名为 `admin`；
> 迁移 `0031_drop_tenant` 不可逆，上线前需在生产库副本演练。

- [ ] **Step 3: 最终校验**

Run: `pytest -q && cd services/admin_ui && npm run check && npm run test && npm run build`
Expected: 全绿。

---

## 自查记录

- 设计 §5.2 预检 → Task 1；§5.3 Casbin 去域 → Task 2；§5.4 角色改名 → Task 3；
  §5.5 权限绑定去作用域 → Task 4（迁移）+ Task 6（读写路径）；§5.6 管理端资源域 → Task 6；
  §5.7 客户端 → Task 7；标签类参数 → Task 8；§5.8 前端 → Task 9；§5.9 迁移 → Task 4；
  §5.10 测试 → Task 10。
- 未覆盖：设计 §13 提到的 `services/dispatcher` / `services/studio` / `services/sandbox` 内部细节，
  Task 8 只给了改法与 grep 校验，实施时需逐个确认调用方。
