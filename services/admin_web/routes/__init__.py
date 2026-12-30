"""管理端路由包。

每个业务域一个模块，模块暴露 ``register(app)``；``register_all`` 负责
按**固定顺序**注册全部路由。

顺序是行为的一部分：Starlette 首个匹配 path 的路由胜出。域模块不 import
app 对象（由参数传入），避免与 ``services.admin_web.app`` 形成循环导入。

Ludic 视图层下线后（V4.10 阶段 E），这里只剩**管理面 JSON API** 与
必须留在 Python 侧的认证动作：登录/登出/OAuth 回调（``auth``）与
忘记密码（``auth_password``）。业务页面的读写全部走 ``/admin/api/*``，
**Python 不再渲染任何前端页面**——所有页面（含登录页与画布）均由
SvelteKit 渲染。

V4.12 起 admin-ui 是纯静态站点（SSG）：``admin_ui`` 模块在 ``/admin`` 下
同源分发构建产物（预渲染 HTML 壳、``_app`` 资源与 ``200.html`` 回退页），
**必须排在最后注册**——它的通配路由兜住所有没命中具体端点的 ``/admin/**``。
"""

from __future__ import annotations

from typing import Any


def register_all(app: Any) -> None:
    """按既定顺序注册各域路由。

    顺序必须与重构前**逐条一致**——``tests/snapshots/admin/routes.json``
    会把顺序一起比对，改动顺序会让那条测试变红。``admin_ui`` 必须留在
    最后：它的 ``/admin/{path:path}`` 通配路由会兜住后面所有没匹配的路径。
    """
    from services.admin_web.routes import (
        api,
        api_access,
        api_access_components,
        api_access_mappings,
        api_access_roles,
        api_access_roles_write,
        api_access_workspace,
        api_agents,
        api_agents_write,
        api_audit,
        api_llm,
        api_llm_probe,
        api_mcp,
        api_mcp_write,
        api_oauth_providers,
        api_platform_admins,
        api_preferences,
        api_skills,
        api_skills_package,
        api_tools,
        api_undo,
        admin_ui,
        api_workflows,
        auth,
        auth_password,
    )

    for module in (
        auth,
        auth_password,
        api,
        api_agents,
        api_llm,
        api_llm_probe,
        api_skills,
        api_skills_package,
        api_tools,
        api_mcp,
        api_workflows,
        api_oauth_providers,
        api_access,
        api_access_components,
        api_access_roles,
        api_access_roles_write,
        api_access_mappings,
        api_access_workspace,
        api_platform_admins,
        api_preferences,
        api_audit,
        api_undo,
        admin_ui,
    ):
        module.register(app)
