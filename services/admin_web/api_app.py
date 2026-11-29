"""管理服务的 FastAPI 应用：承载管理面路由（V4.11）。

## 为什么管理服务里还有一个 FastAPI 应用

Ludic 视图层下线后，admin-web 的页面由 SvelteKit 渲染，管理面读写走
``/admin/api/*``（Ludic 风格的 ``@api_route``）。但 V4 之前那套**管理面
JSON API**（``/api/agents``、``/api/skills``、``/api/workflows`` …）是
FastAPI 写的，鉴权用后台 Session + Casbin。

V4.11 把这批路由从**客户端服务**整体搬到这里，理由是硬的：

- 这些路由要读后台身份与授权表（``admin_user`` / ``admin_session`` /
  ``casbin_rule`` / ``oauth_role_mapping`` / ``authz_policy_version``）；
- 只要它们还挂在客户端服务上，客户端的**数据库账号**就必须保留这些表的
  权限，客户端账号就能读到后台身份数据——两边就不独立了。

搬过来之后：

- 客户端容器只剩终端用户侧的路由，数据库账号可以彻底收回管理域表权限；
- 管理容器同时提供 ``/admin/api/*``（SvelteKit 用）与 ``/api/*``（这批
  路由的历史路径，向后兼容，测试也走这里）。

## 会话从哪来

这些路由的依赖是 ``app.api.deps.DbSession``，默认绑**客户端**引擎。管理
服务里通过 ``dependency_overrides`` 换成**管理账号**的会话
（``services.admin_web.db.AdminSessionLocal``）——路由代码一行不用改，连接
身份换了。

## 错误形状

与客户端服务共用 :mod:`app.api.error_handlers`，两边响应体一致。
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.api.error_handlers import register_error_handlers
from app.config.settings import settings
from app.core.body_limit import BodySizeLimitMiddleware, scope_header
from services.admin_web import db as admin_db
from services.admin_web.legacy import (
    admin_user,
    agent,
    llm_endpoint,
    mcp,
    oauth_provider,
    skill,
    tool_audit,
    workflow,
)

#: 管理面路由表。构造放在这里而不是 ``app.api.router``：客户端进程 import
#: 后者时不该把后台鉴权代码（admin_user / casbin_rule …）一起拉进来。
admin_router = APIRouter()
admin_router.include_router(agent.router)
admin_router.include_router(llm_endpoint.router)
admin_router.include_router(mcp.router)
admin_router.include_router(skill.router)
admin_router.include_router(tool_audit.router)
admin_router.include_router(workflow.router)
admin_router.include_router(oauth_provider.router)
admin_router.include_router(admin_user.router)


async def admin_get_db() -> AsyncIterator[AsyncSession]:
    """管理账号的请求级会话。

    覆盖 ``app.api.deps.get_db``：默认那个走客户端引擎（``DATABASE_URL``），
    管理服务里必须走管理引擎（``ADMIN_DATABASE_URL``）——管理域表的权限
    只在管理账号上。
    """
    async with admin_db.AdminSessionLocal() as session:
        yield session


async def _admin_elevated(scope) -> bool:
    """请求是否拥有可上传 Skill 的后台 Session 与权限。

    技能包上传要更大的请求体额度，但**只对有后台身份的人放宽**——无条件
    放宽等于给未认证的调用方开了一个大缓冲口。
    """
    from app.core.admin_auth import resolve_admin_request
    from app.core.admin_authz import casbin_service
    from starlette.requests import Request

    if not scope_header(scope, "cookie"):
        return False
    try:
        async with admin_db.AdminSessionLocal() as db:
            principal = await resolve_admin_request(db, Request(scope))
            if principal is None:
                return False
            if principal.is_platform_super_admin:
                return True
            return await casbin_service.can(
                db,
                user_id=principal.user_id or "",
                tenant_id=principal.tenant_id or settings.auth_default_tenant,
                object_name="skill",
                action="write",
            )
    except Exception:  # noqa: BLE001 - 请求体限制必须 fail-closed
        return False


def build_api_app(
    *,
    include_client_routes: bool = False,
    lifespan=None,
) -> FastAPI:
    """构造管理服务的 FastAPI 应用。

    Args:
        include_client_routes: 是否同时挂上终端用户侧的路由。生产上默认
            **不挂**：管理容器只提供管理面能力，聊天/运行这些留在客户端
            容器。测试里可以打开，让一个客户端同时访问两个域。
        lifespan: 可选的生命周期钩子。生产上**不传**——管理容器不需要
            checkpointer、studio 客户端这些运行期资源；测试里会传客户端
            应用的那一套，好让端到端用例能跑真实的 run 生命周期。
    """
    app = FastAPI(
        title="web-agent 管理面 API",
        version="1",
        description="管理面 JSON API（Agent / Workflow / LLM / MCP / Skill / 审计）",
        lifespan=lifespan,
    )
    app.dependency_overrides[get_db] = admin_get_db
    register_error_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.rstrip("/") for origin in settings.auth_allowed_origins],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Accel-Buffering"],
    )
    # 技能上传的额度比全局上限大，但只对有后台身份的人放宽。
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_request_bytes,
        path_limits={"/api/skills": settings.skill_upload_max_bytes},
        elevated_allowed=_admin_elevated,
    )
    app.include_router(admin_router)
    if include_client_routes:
        # 延迟导入：客户端路由会拖进 LangGraph、编排器这些运行期依赖，
        # 管理镜像不装它们（见 requirements.admin.txt）。
        from app.api.router import client_router

        app.include_router(client_router)
    return app


#: 管理容器使用的应用实例。
api_app = build_api_app()


__all__ = ["admin_get_db", "admin_router", "api_app", "build_api_app"]

