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
        exists = bind.execute(
            sa.text(
                "SELECT id FROM casbin_rule "
                "WHERE ptype = 'g' AND v0 = :child AND v1 = :parent AND v2 = :domain"
            ),
            {
                "child": f"role:{child}",
                "parent": f"role:{parent}",
                "domain": ROLE_DOMAIN,
            },
        )
        # 离线 DDL 渲染（``alembic upgrade head --sql``）不会真正执行查询，
        # ``execute`` 返回 None；那里只需继续渲染 INSERT。
        if exists is not None and exists.first() is not None:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, v4, v5) "
                "VALUES (:ptype, :v0, :v1, :v2, NULL, NULL, NULL)"
            ),
            {
                "ptype": "g",
                "v0": f"role:{child}",
                "v1": f"role:{parent}",
                "v2": ROLE_DOMAIN,
            },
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
