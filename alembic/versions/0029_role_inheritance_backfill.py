"""默认角色继承改为运行时数据：存量库补写继承 g 规则（审查 I11）。

Revision ID: b7c4d1e9a3f2
Revises: f9b3d2c6e8a1
Create Date: 2026-12-27

V4.23 之前，内置角色的继承关系（``operator → viewer``、
``tenant_admin → operator/viewer``）是 Python 里一张写死的
``ROLE_IMPLICATION`` 表：登录同步时把蕴含结果额外补写成用户**直接持有**的
角色。于是管理员在权限管理页撤掉继承后，下一次 OAuth 登录又被补回来，撤权
彻底失效。

现在继承只认数据库里的 Casbin ``g`` 规则（``role:子 → role:父``，
域 ``tenant:*``）。代码里删掉硬编码表之后，**已有部署的库里还没有这些规则**，
所以这里按内置默认值补写一次（幂等：规则已存在就跳过）。

补写后把 ``authz_policy_version`` 加一，多副本部署里其它副本会跟着刷新内存
里的 Casbin 策略。

**离线产物**：本迁移的 DML 一律用**字面量**而不是绑定参数——alembic 的离线
模式（``alembic upgrade head --sql``）不把绑定参数内联，带参数的语句会被
渲染成 ``VALUES (NULL, NULL, NULL, NULL, NULL, NULL, NULL)``：DBA 拿离线
产物手工执行会插进一整行全 NULL 的垃圾数据，而真正的角色继承关系一条都
没写进去（离线部署出来的库与在线迁移行为不一致）。字面量的值来自模块级常量
（``DEFAULT_ROLE_INHERITANCE`` / ``ROLE_DOMAIN``），不是外部输入，没有注入面。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "b7c4d1e9a3f2"
down_revision = "f9b3d2c6e8a1"
branch_labels = None
depends_on = None

#: 角色定义（含角色继承的 g 规则）统一存放的域名。
ROLE_DOMAIN = "tenant:*"

#: 与 ``app.core.admin_authz.DEFAULT_ROLE_INHERITANCE`` 保持一致。
DEFAULT_ROLE_INHERITANCE: tuple[tuple[str, str], ...] = (
    ("operator", "viewer"),
    ("tenant_admin", "operator"),
    ("tenant_admin", "viewer"),
)


def upgrade() -> None:
    """按内置默认值补写角色继承 g 规则（缺哪条补哪条）。"""
    bind = op.get_bind()
    added = 0
    for child, parent in DEFAULT_ROLE_INHERITANCE:
        child_role = f"role:{child}"
        parent_role = f"role:{parent}"
        # 值用**字面量**而不是绑定参数：离线渲染（``alembic upgrade head
        # --sql``）不把绑定参数内联，带参数会被渲染成 ``v0 = NULL``——
        # DBA 拿离线产物手工执行会插进一整行全 NULL 的垃圾数据，而真正的
        # 角色继承关系一条都没写进去（离线部署出来的库与在线迁移行为不一致）。
        # 值全部来自模块级常量（``DEFAULT_ROLE_INHERITANCE`` / ``ROLE_DOMAIN``），
        # 不是外部输入，没有注入面。
        exists = bind.execute(
            sa.text(
                f"SELECT id FROM casbin_rule "
                f"WHERE ptype = 'g' AND v0 = '{child_role}' "
                f"AND v1 = '{parent_role}' AND v2 = '{ROLE_DOMAIN}'"
            )
        )
        # 离线 DDL 渲染（``alembic upgrade head --sql``）不会真正执行查询，
        # ``execute`` 返回 None；那里只需继续渲染 INSERT。
        if exists is not None and exists.first() is not None:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, v4, v5) "
                f"VALUES ('g', '{child_role}', '{parent_role}', '{ROLE_DOMAIN}', "
                "NULL, NULL, NULL)"
            )
        )
        added += 1
    if added:
        bind.execute(
            sa.text(
                "UPDATE authz_policy_version SET version = version + 1 WHERE id = 1"
            )
        )


def downgrade() -> None:
    """不可逆：无法区分哪些继承是升级补写的、哪些是管理员新建的，保持现状。"""
    return
