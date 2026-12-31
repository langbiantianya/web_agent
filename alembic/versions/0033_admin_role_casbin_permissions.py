"""内置 admin 角色补上 casbin.role_read / casbin.role_manage（V4.41）。

Revision ID: f4a2c8d91b07
Revises: e2b7c4d91a03
Create Date: 2026-12-31

V4.18 把「页面权限 / 组件权限 / 角色与权限」三个页面合成了一张「权限管理」
（``/admin/access``）：页面本身的所需权限是 ``admin_ui.manage``，页内三个组件
各自还要自己的权限——角色列表 ``role_list`` 要 ``casbin.role_read``、角色权限树
``permission_tree`` 要 ``casbin.role_manage``、页面 / 组件绑定树 ``binding_tree``
要 ``admin_ui.manage``。

内置 ``role:admin`` 的默认策略（``app.core.admin_authz.DEFAULT_POLICIES``）里
只给了 ``admin_ui.manage`` 与 ``casbin.mapping_manage``，缺了 ``casbin`` 的
``role_read`` / ``role_manage`` 两条。后果是：SSO 登录、映射到 ``admin`` 角色的
管理员进得去「权限管理」页（页面可见性只看 ``admin_ui.manage``），但一按保存
就 404——``PUT /admin/api/access/roles/{code}``（以及建角色、改继承、删角色）
在 ``authorize(write=True, component_code="permission_tree")`` 这一关被
``can_show_component`` 挡住；同时 ``may_bind_permissions`` 也不允许把
``casbin.role_manage`` 绑给任何角色（非超管只能绑自己拥有的权限）。

这里给存量库的 ``role:admin`` 补上这两条 ``p`` 规则（幂等：已存在就跳过），
随后把 ``authz_policy_version`` 加一，多副本部署里其它副本会跟着刷新内存里的
Casbin 策略。新库走 ``DEFAULT_POLICIES``，不需要本迁移。

**离线产物**：DML 一律用**字面量**而不是绑定参数（与 0029 同一口径）——
``alembic upgrade head --sql`` 不内联绑定参数，带参数会渲染成 ``VALUES (NULL…)``。
字面量的值来自模块级常量，不是外部输入，没有注入面。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "f4a2c8d91b07"
down_revision = "e2b7c4d91a03"
branch_labels = None
depends_on = None

#: 与 ``app.core.admin_authz.DEFAULT_POLICIES`` 里 role:admin 的 casbin 权限保持一致。
ADMIN_CASBIN_POLICIES: tuple[tuple[str, str], ...] = (
    ("role:admin", "role_read"),
    ("role:admin", "role_manage"),
)


def upgrade() -> None:
    """给 role:admin 补写 casbin.role_read / casbin.role_manage（缺哪条补哪条）。"""
    bind = op.get_bind()
    added = 0
    for subject, action in ADMIN_CASBIN_POLICIES:
        exists = bind.execute(
            sa.text(
                "SELECT id FROM casbin_rule WHERE ptype = 'p' "
                f"AND v0 = '{subject}' AND v1 = 'casbin' AND v2 = '{action}'"
            )
        )
        # 离线渲染（``alembic upgrade head --sql``）不真正执行查询，返回 None。
        if exists is not None and exists.first() is not None:
            continue
        bind.execute(
            sa.text(
                "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, v4, v5) "
                f"VALUES ('p', '{subject}', 'casbin', '{action}', NULL, NULL, NULL)"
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
    """不可逆：分不清哪条是升级补写的、哪条是管理员自己加的，保持现状。"""
    return
