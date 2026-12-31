"""路由注册。

## 两个域，两个路由表

客户端服务与独立 admin-web **各管各的路由**：

- :data:`client_router` —— 终端用户侧：登录、会话目录、会话历史、运行、
  自检、工具目录。全部用**用户会话**（``app_user`` / ``user_session``）鉴权。
- :data:`admin_router` —— 管理面：Agent / Workflow / LLM 端点 / MCP / Skill /
  工具审计 / 登录供应商。全部用**后台会话**（``admin_user`` / ``casbin_rule``）
  鉴权，**只挂在管理服务上**。

## 为什么管理面路由不能留在客户端服务

管理面路由要读后台身份与授权数据（``admin_user`` / ``admin_session`` /
``casbin_rule`` / ``oauth_role_mapping`` / ``authz_policy_version``）。只要
客户端服务还挂着它们，客户端的**数据库账号**就必须保留这些表的权限——两边
就又不独立了，客户端账号能读到后台身份数据。

所以 V4.11 把管理面路由整体搬到 admin-web：

- 客户端容器只剩 :data:`client_router`；
- 管理容器同时提供 ``/admin/api/*``（SvelteKit 用）与 ``/api/*``（同一批
  路由的历史路径，向后兼容）。

管理面路由表在 :mod:`services.admin_web.api_app` 里构造——**不**在这里，
免得客户端进程 import 时把后台鉴权代码一起拉进来。
"""

from fastapi import APIRouter

from app.api.routes import (
    auth,
    catalog,
    conversation,
    health,
    run,
    run_interaction,
    selfcheck,
    tool,
)

#: 终端用户侧路由（客户端容器）。
client_router = APIRouter()
client_router.include_router(health.router)
client_router.include_router(auth.router)
client_router.include_router(catalog.router)
client_router.include_router(conversation.router)
client_router.include_router(run.router)
client_router.include_router(run_interaction.router)
client_router.include_router(selfcheck.router)
client_router.include_router(tool.router)

#: 兼容别名：客户端侧的路由表。
api_router = client_router

__all__ = [
    "api_router",
    "client_router",
]

