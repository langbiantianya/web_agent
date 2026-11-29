"""API 层。

**刻意不在这里 import 路由表**：``app.api.router`` 会把运行期依赖
（LangGraph、编排器、Redis 客户端…）一起拉进来，而管理服务只需要
``app.api.deps`` 与 ``app.api.admin_deps``——它不装也不该装那些依赖。

要拿路由表请直接 ``from app.api.router import client_router``。
"""

from app.api.deps import DbSession, get_db

__all__ = ["DbSession", "get_db"]
