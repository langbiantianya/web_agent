"""权限管理不再按域名分权：存量角色定义统一归到 ``tenant:*``（V4.20）。

Revision ID: d5b8e3c1f047
Revises: c4d9e2f7a1b3
Create Date: 2026-12-26

V4.20 之前权限管理页允许给角色挑域名（``*`` / ``tenant:*`` / ``tenant:<id>``），
角色定义（Casbin 的 ``p`` 规则与角色继承的 ``g`` 规则）按域名分散存放。
现在这个选项已经删掉：**角色不分域名**，一律是全局角色——策略统一写在
``tenant:*`` 域（经 keyMatch2 匹配任意租户，内置角色一直就是这么存的）。

升级时把存量数据归一（三步都幂等，重复执行没有副作用）：

1. ``p`` 规则（``role:x`` → 权限）：``v1`` 统一改成 ``tenant:*``；
2. 角色继承 ``g`` 规则（``role:x`` → ``role:y``）：``v2`` 统一改成 ``tenant:*``；
3. 归一后可能撞出完全重复的行（同一角色在两个域下有一模一样的权限）：
   按 ``(ptype, v0, v1, v2, v3, v4, v5)`` 去重，只留 id 最小的一条。

**只动 ``v0 LIKE 'role:%'`` 的行**：``user:%`` 开头的成员 ``g`` 规则本来就按
租户域记录（谁在哪个租户里担任哪个角色），不属于「角色定义」，原样保留。
同时把 ``authz_policy_version`` 加一，多副本部署时其它副本会跟着刷新内存里的
Casbin 策略，不会留着旧域名的规则继续判定。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "d5b8e3c1f047"
down_revision = "c4d9e2f7a1b3"
branch_labels = None
depends_on = None

#: 角色定义统一落到的 Casbin 域名：匹配所有租户。
TARGET_DOMAIN = "tenant:*"


def upgrade() -> None:
    """把存量角色定义（p 规则 + 角色继承 g 规则）归到 ``tenant:*`` 并去重。"""
    bind = op.get_bind()
    # 目标域名用**字面量**而不是绑定参数：离线渲染（``alembic upgrade head
    # --sql``）不把绑定参数内联，带参数会被渲染成 ``SET v1 = NULL``——
    # DBA 拿离线产物手工执行会把角色的权限规则清空。值是代码里的常量。
    bind.execute(
        sa.text(
            f"UPDATE casbin_rule SET v1 = '{TARGET_DOMAIN}' "
            "WHERE ptype = 'p' AND v0 LIKE 'role:%' "
            f"AND COALESCE(v1, '') <> '{TARGET_DOMAIN}'"
        ),
    )
    bind.execute(
        sa.text(
            f"UPDATE casbin_rule SET v2 = '{TARGET_DOMAIN}' "
            "WHERE ptype = 'g' AND v0 LIKE 'role:%' "
            f"AND COALESCE(v2, '') <> '{TARGET_DOMAIN}'"
        ),
    )
    # 版本号先加一：多副本部署时其它副本会跟着刷新内存里的
    # Casbin 策略，不会留着旧域名的规则继续判定。
    bind.execute(
        sa.text(
            "UPDATE authz_policy_version SET version = version + 1 WHERE id = 1"
        )
    )
    # 去重要先把行读出来再按 id 删（各数据库的子查询 DELETE 语法不一样）。
    # 离线渲染（``alembic upgrade head --sql``）不会真正执行，execute 返回 None，那时只渲染前面三条语句即可。
    result = bind.execute(
        sa.text(
            "SELECT id, ptype, v0, v1, v2, v3, v4, v5 FROM casbin_rule "
            "WHERE v0 LIKE 'role:%' ORDER BY id"
        )
    )
    if result is None:
        return
    seen: set[tuple[object, ...]] = set()
    for row in result.all():
        key = tuple(row[1:])
        if key in seen:
            bind.execute(
                sa.text("DELETE FROM casbin_rule WHERE id = :row_id"),
                {"row_id": row[0]},
            )
        else:
            seen.add(key)


def downgrade() -> None:
    """不可逆：原来的域名信息已经丢掉，无从还原。回滚代码即可保留当前全局角色。"""
    return