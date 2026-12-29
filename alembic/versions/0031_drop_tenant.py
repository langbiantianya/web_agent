"""彻底删除多租户：删 tenant_id / binding_scope 列，改唯一约束，折叠 Casbin 域，角色改名。

分库部署时目标库可能只有其中一半的表，所以每一步都先判断表/列/索引是否存在，
不存在就跳过——同一个迁移在客户端库和管理端库都能跑。

**可重跑**：MySQL 的 DDL 是隐式提交的，中途失败会留下"改了一半"的库（而
``alembic_version`` 还停在 0030）。所以**结构步骤**（删索引 / 唯一约束 / 列）
与**数据步骤**（Casbin 折叠 / 角色改名 / 去重 / 版本递增 / 删租户绑定）均已
做成幂等，可安全重跑：

- 结构步骤全部先判存在性——索引、唯一约束（按**列组合**）、列各有各的守卫——
  重跑时跳过已经做完的部分；
- ``p`` 行折叠靠 ``v3 IS NOT NULL`` 守卫识别**未折叠**行（旧列位 ``v3`` 是操作名
  必非空，折后 ``v3 = NULL``），已折叠行不会被再折一次把对象名冲掉；
- ``g`` 行折叠本身幂等（只清 ``v2..v5``），改名与去重同样幂等；
- ``authz_policy_version`` 每次重跑都会**再递增一次**——这是预期的无害行为：
  它只是缓存失效器，多递增一次只会让其它副本多刷新一遍策略。

**不可逆**：多租户数据一旦删掉就找不回来了。升级前必须先跑
``python -m scripts.tenant_preflight``，它只读地扫一遍两张库；发现非
``default`` 的租户数据、或权限绑定有 global/tenant 双份，就**中止**，
由人决定怎么处理——本迁移**不做任何自动合并**。

**离线产物**：``alembic upgrade head --sql`` 生成的 SQL 里，本迁移的 DML
一律用**字面量**而不是绑定参数——alembic 的离线模式不把绑定参数内联，带
参数的语句会被渲染成 ``UPDATE casbin_rule SET v0 = NULL WHERE v0 = NULL``，
DBA 拿离线产物手工执行会把 Casbin 规则清空、权限全失。字面量的值都是代码里
的常量（角色名、域名），不是外部输入，没有注入面。

Revision ID: d1f0a7c93b52
Revises: c3f7a9b2d4e6
Create Date: 2026-12-28
"""

from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "d1f0a7c93b52"
down_revision = "c3f7a9b2d4e6"
branch_labels = None
depends_on = None

#: 迁移自己的日志通道。alembic 的 ``fileConfig`` 会把它接到控制台，
#: 多副本部署时运维能从日志里看出"这一步动了多少行"。
logger = logging.getLogger("alembic.runtime.migration")

#: 唯一允许存在的租户标识。库里出现别的取值一律中止迁移。
DEFAULT_TENANT = "default"

#: 内置角色改名前后的名字。
OLD_ADMIN_ROLE = "role:tenant_admin"
NEW_ADMIN_ROLE = "role:admin"

#: 旧的内置角色代码（``oauth_role_mapping.role_code`` 用的是不带前缀的那个）。
OLD_ADMIN_ROLE_CODE = "tenant_admin"
NEW_ADMIN_ROLE_CODE = "admin"

#: 需要删掉 ``tenant_id`` 列的表。
#:
#: 不含两张权限绑定表——它们还要顺带删 ``binding_scope``、换唯一约束，
#: 结构改动更复杂，单独处理。
TENANT_TABLES: tuple[str, ...] = (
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

#: 只删 ``tenant_id`` 一列的表——其余几张还要顺带把唯一约束换成单列。
PLAIN_TENANT_TABLES: tuple[str, ...] = (
    "agent",
    "mcp_server",
    "oauth_login_attempt",
    "conversation_owner_event",
    "tool_call_audit",
    "admin_user",
    "admin_audit_event",
)

#: 两张权限绑定表：同时删 ``tenant_id`` 与 ``binding_scope``，唯一约束换单列。
PERMISSION_TABLES: tuple[str, ...] = (
    "admin_page_permission",
    "admin_component_permission",
)

#: 预检要扫的表（13 张：模型层带 tenant_id 列的全部表）。
#:
#: 与 ``scripts/tenant_preflight.py`` 的白名单一一对应——两边漏掉同一张表，
#: 预检就会放行迁移静默丢数据。
PREFLIGHT_TABLES: tuple[str, ...] = TENANT_TABLES + PERMISSION_TABLES

#: 权限绑定的冲突判定键。同一个键出现多种 ``binding_scope`` 就是冲突：
#: 折叠成单列唯一约束之后这些行会撞键。
BINDING_KEYS: dict[str, tuple[str, ...]] = {
    "admin_page_permission": ("page_code", "object_name", "action_name"),
    "admin_component_permission": (
        "page_code",
        "component_code",
        "object_name",
        "action_name",
    ),
}

#: 随 ``tenant_id`` 一起失效的索引。
TENANT_INDEXES: tuple[tuple[str, str], ...] = (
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


def _is_offline() -> bool:
    """当前是不是离线渲染模式（``alembic upgrade head --sql``）。

    离线模式不连库：表是否存在查不到、数据也读不出来。迁移在这种模式下
    只用来**生成 DDL 供人检查**，不真的执行——所以一律按「单库全表」处理。
    """
    return bool(op.get_context().as_sql)


def _has_table(conn, name: str) -> bool:
    """目标库里有没有这张表（分库部署时可能只有一半）。

    离线渲染模式下查不到表，一律当作「有」——那时的目的是把 DDL 生成出来，
    不是真的执行。
    """
    if _is_offline():
        return True
    return bool(sa.inspect(conn).has_table(name))


def _has_column(conn, table: str, column: str) -> bool:
    """目标表里有没有这一列。

    离线渲染模式下查不到列，一律当作「有」，理由同 :func:`_has_table`。
    """
    if _is_offline():
        return True
    inspector = sa.inspect(conn)
    if not inspector.has_table(table):
        return False
    return column in {col["name"] for col in inspector.get_columns(table)}


def _has_index(conn, table: str, index: str) -> bool:
    """目标表里有没有这个索引。

    离线渲染模式下查不到索引，一律当作「有」，理由同 :func:`_has_table`。

    **必须有这层守卫**：MySQL 的 DDL 隐式提交，迁移中途失败会留下"索引已经
    删了一半、但 ``alembic_version`` 还停在 0030"的库。重跑时裸
    ``DROP INDEX`` 会直接报"索引不存在"——迁移就变成不可重跑，只能人工恢复。
    """
    if _is_offline():
        return True
    inspector = sa.inspect(conn)
    if not inspector.has_table(table):
        return False
    return any(item["name"] == index for item in inspector.get_indexes(table))


def _unique_constraint_columns(
    conn, table: str, name: str
) -> tuple[str, ...] | None:
    """目标表上那个具名唯一约束覆盖哪些列；没有就返回 ``None``。

    离线渲染模式下查不到，返回 ``None``——理由同 :func:`_has_table`。
    """
    if _is_offline():
        return None
    inspector = sa.inspect(conn)
    if not inspector.has_table(table):
        return None
    for item in inspector.get_unique_constraints(table):
        if item["name"] == name:
            return tuple(item.get("column_names") or ())
    return None


def _affected(result) -> int:
    """取一条 DML 影响的行数；离线渲染模式下返回 0（没有真的执行）。"""
    if result is None:
        return 0
    return int(result.rowcount or 0)


def _preflight(conn) -> None:
    """预检：库里还有多租户数据就中止，不做自动合并。

    两类问题会中止迁移：

    1. 任一目标表里出现非 ``default`` 的 ``tenant_id``；
    2. 权限绑定表里同一个权限键出现多种 ``binding_scope``——折叠成单列
       唯一约束之后这些行会撞键。

    离线渲染模式读不到数据，直接跳过。
    """
    if _is_offline():
        return
    for table in PREFLIGHT_TABLES:
        if not _has_table(conn, table) or not _has_column(conn, table, "tenant_id"):
            continue
        rows = conn.execute(
            sa.text(f"SELECT DISTINCT tenant_id FROM {table}")  # noqa: S608 - 固定表名白名单
        ).scalars().all()
        bad = [row for row in rows if row is not None and row != DEFAULT_TENANT]
        if bad:
            raise RuntimeError(f"预检失败：{table} 存在非 default 租户 {bad}，迁移中止")
    for table, keys in BINDING_KEYS.items():
        if not _has_table(conn, table) or not _has_column(conn, table, "binding_scope"):
            continue
        key_sql = ", ".join(keys)
        conflicts = conn.execute(
            sa.text(
                f"SELECT {key_sql}, COUNT(DISTINCT binding_scope) FROM {table} "  # noqa: S608 - 固定表名白名单
                f"GROUP BY {key_sql} HAVING COUNT(DISTINCT binding_scope) > 1"
            )
        ).all()
        if conflicts:
            raise RuntimeError(
                f"预检失败：{table} 存在 global/tenant 冲突 {conflicts}，迁移中止"
            )


def _fold_casbin(conn) -> None:
    """折叠 Casbin 的域名维度，并把内置角色 ``tenant_admin`` 改名成 ``admin``。

    旧列位：``p`` 行 ``v0=sub, v1=dom, v2=obj, v3=act``；``g`` 行
    ``v0=sub, v1=role, v2=dom``。新列位：``p`` 行 ``v0=sub, v1=obj, v2=act``；
    ``g`` 行 ``v0=sub, v1=role``。

    **改名必须排在折叠前面**：``g`` 行的角色名在 ``v1``，``p`` 行在 ``v0``；
    折叠之后 ``p`` 行的 ``v1`` 变成了对象名，再改就改错地方了。

    改名语句用**字面量**而不是绑定参数：离线渲染（``alembic upgrade head
    --sql``）不把绑定参数内联，带参数会被渲染成 ``SET v0 = NULL``——
    DBA 拿离线产物手工执行会把规则清空。值都是代码里的常量，没有注入面。

    **幂等**：``p`` 行折叠带 ``v3 IS NOT NULL`` 守卫——旧列位 ``v3`` 是操作名，
    必非空；折叠后 ``v3 = NULL``。重跑时（MySQL DDL 隐式提交，DML 已落库但
    ``alembic_version`` 还停在 0030）已经折好的行不会再折一次：没有这层守卫
    的话 ``v1 ← v2`` 会让操作名覆盖对象名，对象丢失且退出码仍是 0（静默损坏）。
    ``g`` 行折叠只清 ``v2..v5``，本身幂等，不需要守卫。
    """
    if not _has_table(conn, "casbin_rule"):
        return
    renamed = _affected(
        conn.execute(
            sa.text(
                f"UPDATE casbin_rule SET v0 = '{NEW_ADMIN_ROLE}' "
                f"WHERE v0 = '{OLD_ADMIN_ROLE}'"
            )
        )
    )
    renamed += _affected(
        conn.execute(
            sa.text(
                f"UPDATE casbin_rule SET v1 = '{NEW_ADMIN_ROLE}' "
                f"WHERE v1 = '{OLD_ADMIN_ROLE}'"
            )
        )
    )
    folded_p = _affected(
        conn.execute(
            sa.text(
                "UPDATE casbin_rule SET v1 = v2, v2 = v3, v3 = NULL, v4 = NULL, "
                "v5 = NULL WHERE ptype = 'p' AND v3 IS NOT NULL"
            )
        )
    )
    folded_g = _affected(
        conn.execute(
            sa.text(
                "UPDATE casbin_rule SET v2 = NULL, v3 = NULL, v4 = NULL, v5 = NULL "
                "WHERE ptype = 'g'"
            )
        )
    )
    deduped = _dedup_casbin(conn)
    logger.info(
        "0031：Casbin 折叠完成——改名 %d 条、p 行折叠 %d 条、g 行折叠 %d 条、"
        "去重删除 %d 条",
        renamed,
        folded_p,
        folded_g,
        deduped,
    )


def _dedup_casbin(conn) -> int:
    """折叠后可能出现完全重复的行，按 ``(ptype, v0..v5)`` 去重，只留 id 最小的。

    先把行读出来再按 id 删：``DELETE ... WHERE id NOT IN (SELECT ... FROM 同一张表)``
    在 MySQL 上直接报 1093（不能从正在删除的表里选）。

    Returns:
        删掉了几条重复行（离线渲染模式下是 0）。
    """
    result = conn.execute(
        sa.text(
            "SELECT id, ptype, v0, v1, v2, v3, v4, v5 FROM casbin_rule ORDER BY id"
        )
    )
    if result is None:
        # 离线渲染：没有真实数据可去重。
        return 0
    seen: set[tuple[object, ...]] = set()
    removed = 0
    for row in result.all():
        key = tuple(row[1:])
        if key in seen:
            conn.execute(
                sa.text("DELETE FROM casbin_rule WHERE id = :row_id"),
                {"row_id": row[0]},
            )
            removed += 1
        else:
            seen.add(key)
    return removed


def _rename_oauth_roles(conn) -> None:
    """把 ``oauth_role_mapping`` 里的 ``tenant_admin`` 角色映射改成 ``admin``。

    同样用**字面量**：离线产物里必须能看到真实的角色名（见模块 docstring）。
    """
    if not _has_table(conn, "oauth_role_mapping"):
        return
    changed = _affected(
        conn.execute(
            sa.text(
                f"UPDATE oauth_role_mapping SET role_code = '{NEW_ADMIN_ROLE_CODE}' "
                f"WHERE role_code = '{OLD_ADMIN_ROLE_CODE}'"
            )
        )
    )
    logger.info("0031：oauth_role_mapping 角色改名 tenant_admin→admin，改了 %d 条", changed)


def _bump_policy_version(conn) -> None:
    """递增策略版本：多副本部署时其它副本会刷新内存里的 Casbin 策略。

    不递增的话，别的副本会一直用着带旧域名的策略判定权限。

    迁移重跑时会**再递增一次**——这是预期的无害行为：它只是缓存失效器，
    多递增一次只会让其它副本多刷新一遍策略，不需要为它做幂等守卫。
    """
    if not _has_table(conn, "authz_policy_version"):
        return
    conn.execute(
        sa.text("UPDATE authz_policy_version SET version = version + 1 WHERE id = 1")
    )
    current = conn.execute(
        sa.text("SELECT version FROM authz_policy_version WHERE id = 1")
    )
    if current is not None:
        logger.info(
            "0031：authz_policy_version 递增到 %s", current.scalar()
        )


def _drop_non_global_bindings(conn) -> None:
    """删掉租户范围的权限绑定，只留全局绑定。

    预检已经保证同一个权限键不会出现多种 ``binding_scope``，所以删完之后
    剩下的行按新唯一键（不含 scope）也不会撞键。
    """
    for table in PERMISSION_TABLES:
        if not _has_table(conn, table) or not _has_column(conn, table, "binding_scope"):
            continue
        deleted = _affected(
            conn.execute(
                sa.text(f"DELETE FROM {table} WHERE binding_scope <> 'global'")  # noqa: S608 - 固定表名白名单
            )
        )
        logger.info("0031：%s 删除租户范围的权限绑定 %d 条", table, deleted)



def _swap_unique_constraints(
    conn,
    table: str,
    drop_constraints: tuple[str, ...],
    create_constraints: tuple[tuple[str, tuple[str, ...]], ...],
    drop_columns: tuple[str, ...],
) -> None:
    """把一张表的租户复合唯一约束换成单列唯一，并删掉随之失效的列。

    每一步都先判存在性：迁移在 MySQL 上失败后可以重跑（MySQL 的 DDL 隐式
    提交，中途失败会留下"改了一半"的表）。已经做完的部分跳过即可。

    **顺序很重要**：先删唯一约束、再删列。列一旦删掉，建在它上面的约束就跟着
    没了，后面想再改约束就无从下手。

    **同名不同列**是这里最容易踩的坑：``admin_page_permission`` 的旧约束
    （带 ``tenant_id`` / ``binding_scope``）与新约束**同名**，只是列不一样。
    只按"名字在不在"判断，就会把"旧约束还在"误判成"新约束已建好"，结果新
    唯一约束根本没建出来。所以这里一律**按列组合**判断：列已经是目标形态就
    跳过（重跑时不误删），否则删旧建新。
    """
    if not _has_table(conn, table):
        return
    targets = {name: columns for name, columns in create_constraints}
    with op.batch_alter_table(table) as batch:
        for name in drop_constraints:
            if _is_offline():
                # 离线渲染查不到结构：一律渲染删除语句。
                batch.drop_constraint(name, type_="unique")
                continue
            current = _unique_constraint_columns(conn, table, name)
            if current is None:
                continue
            if name in targets and current == targets[name]:
                # 已经是目标形态（迁移重跑）：别把它当成旧约束删掉。
                continue
            batch.drop_constraint(name, type_="unique")
        for column in drop_columns:
            if _has_column(conn, table, column):
                batch.drop_column(column)
        for name, columns in create_constraints:
            if _is_offline():
                # 离线渲染查不到结构：一律渲染新建语句。
                batch.create_unique_constraint(name, columns)
                continue
            if _unique_constraint_columns(conn, table, name) == columns:
                continue
            batch.create_unique_constraint(name, columns)


def _drop_tenant_columns(conn) -> None:
    """删掉所有 ``tenant_id`` 列与随它失效的索引，并把唯一约束换成单列。

    **顺序很重要**：先删索引、再删唯一约束、最后删列。列一旦删掉，
    建在它上面的索引与约束就跟着没了，后面想再改约束就无从下手。

    唯一约束统一用 ``drop_constraint(..., type_="unique")``：SQLite 走 batch
    重建表、PostgreSQL 的唯一约束是独立对象，而 MySQL 的唯一约束**就是索引**
    ——alembic 会把它翻译成 ``ALTER TABLE ... DROP INDEX``，这正是 MySQL 唯一
    支持的删法。
    """
    dropped_indexes = 0
    for table, index in TENANT_INDEXES:
        if not _has_table(conn, table) or not _has_index(conn, table, index):
            continue
        op.drop_index(index, table_name=table)
        dropped_indexes += 1

    # app_user：用户名 / 手机 / 邮箱三个租户复合唯一 → 三个单列唯一。
    _swap_unique_constraints(
        conn,
        "app_user",
        drop_constraints=(
            "uq_app_user_tenant_username",
            "uq_app_user_tenant_phone",
            "uq_app_user_tenant_email",
        ),
        create_constraints=(
            ("uq_app_user_username", ("username",)),
            ("uq_app_user_phone", ("phone",)),
            ("uq_app_user_email", ("email",)),
        ),
        drop_columns=("tenant_id",),
    )

    # skill / oauth_provider / conversation：业务主键变成全局唯一。
    _swap_unique_constraints(
        conn,
        "skill",
        drop_constraints=("uq_skill_tenant_code",),
        create_constraints=(("uq_skill_code", ("code",)),),
        drop_columns=("tenant_id",),
    )

    _swap_unique_constraints(
        conn,
        "oauth_provider",
        drop_constraints=("uq_oauth_provider_tenant_code",),
        create_constraints=(("uq_oauth_provider_code", ("code",)),),
        drop_columns=("tenant_id",),
    )

    _swap_unique_constraints(
        conn,
        "conversation",
        drop_constraints=("uq_conversation_tenant_session",),
        create_constraints=(("uq_conversation_session_id", ("session_id",)),),
        drop_columns=("tenant_id",),
    )

    # 权限绑定表：同时删 binding_scope，唯一键去掉 scope 这一段。
    _swap_unique_constraints(
        conn,
        "admin_page_permission",
        drop_constraints=("uq_admin_page_permission",),
        create_constraints=(
            ("uq_admin_page_permission", ("page_code", "object_name", "action_name")),
        ),
        drop_columns=("binding_scope", "tenant_id"),
    )

    _swap_unique_constraints(
        conn,
        "admin_component_permission",
        drop_constraints=("uq_admin_component_permission",),
        create_constraints=(
            (
                "uq_admin_component_permission",
                ("page_code", "component_code", "object_name", "action_name"),
            ),
        ),
        drop_columns=("binding_scope", "tenant_id"),
    )

    # 其余表只有 tenant_id 一列要删。
    dropped_columns = 0
    for table in PLAIN_TENANT_TABLES:
        if not _has_table(conn, table) or not _has_column(conn, table, "tenant_id"):
            continue
        with op.batch_alter_table(table) as batch:
            batch.drop_column("tenant_id")
        dropped_columns += 1

    logger.info(
        "0031：删除租户索引 %d 个、纯租户列 %d 个", dropped_indexes, dropped_columns
    )



def upgrade() -> None:
    """删租户列、折叠 Casbin 域、改角色名、把唯一约束换成单列。"""
    conn = op.get_bind()
    _preflight(conn)
    _fold_casbin(conn)
    _rename_oauth_roles(conn)
    _bump_policy_version(conn)
    _drop_non_global_bindings(conn)
    _drop_tenant_columns(conn)


def downgrade() -> None:
    """不可逆：租户数据与 Casbin 域名已经丢掉，无从还原。

    要回退只能从升级前的备份恢复整个库。
    """
    raise NotImplementedError("0031 不可逆：tenant 数据已删除，请从备份恢复")
