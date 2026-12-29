"""访问控制三页合并成「权限管理」一张树（V4.18）。

Revision ID: c4d9e2f7a1b3
Revises: b7c1e4f90a52
Create Date: 2026-12-24

「页面权限」「组件权限」「角色与权限」三张页面在 V4.18 合并成一张
``access``（``/admin/access``）。旧的三个页面定义（``access_pages`` /
``access_components`` / ``access_roles``）连同它们的组件定义与权限绑定
一并删掉；新页面与它的默认绑定由 ``seed_registry`` 在启动时按下发。

**不删 Casbin 的 p/g 规则**：角色、权限点与继承关系原样保留，换的只是
配置入口。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "c4d9e2f7a1b3"
down_revision = "b7c1e4f90a52"
branch_labels = None
depends_on = None

_LEGACY_PAGES = ("access_pages", "access_components", "access_roles")


def upgrade() -> None:
    """删除被合并的三个旧页面及其组件 / 权限绑定。"""
    bind = op.get_bind()
    for page_code in _LEGACY_PAGES:
        # 值用**字面量**而不是绑定参数：离线渲染（``alembic upgrade head
        # --sql``）不把绑定参数内联，带参数会被渲染成 ``WHERE page_code = NULL``——
        # 删不到任何行，离线部署出来的库与在线迁移出来的库不一致。值来自模块级
        # 常量 ``_LEGACY_PAGES``，不是外部输入，没有注入面。
        for statement in (
            f"DELETE FROM admin_component_permission WHERE page_code = '{page_code}'",
            f"DELETE FROM admin_component_definition WHERE page_code = '{page_code}'",
            f"DELETE FROM admin_page_permission WHERE page_code = '{page_code}'",
            f"DELETE FROM admin_page_definition WHERE code = '{page_code}'",
        ):
            bind.execute(sa.text(statement))


def downgrade() -> None:
    """旧页面由上一版代码的注册表重建：回滚代码后重启即恢复默认绑定。"""
    return
