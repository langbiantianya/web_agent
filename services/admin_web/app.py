"""管理端应用装配。

路由已按业务域拆到 ``services.admin_web.routes``；这里只负责把纯 JSON /
认证 API 应用组装起来：创建 app、装生命周期、加中间件、注册路由。
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from ludic.web import LudicApp, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.core.oauth_login_guard import start_attempt_cleanup, stop_attempt_cleanup
from app.core.studio import (
    StudioStartupError,
    close_studio_client,
    init_studio,
)
from app.core.tools import set_optional_tools_enabled
from services.admin_web.accounts import (
    ensure_owner_super_admin,
    rotate_expired_super_admins,
)
from services.admin_web.db import AdminSessionLocal, dispose_admin_engine
from services.admin_web.notifications import notify_password
from services.admin_web.rbac import casbin_service
from services.admin_web.registry import seed_registry

logger = logging.getLogger(__name__)


def _ensure_app_logging() -> None:
    """让应用自己的 INFO 日志进容器日志。

    uvicorn 的默认日志配置**只配 uvicorn 自己的 logger**，根 logger 留在
    WARNING——于是应用里的 INFO 全部被丢掉。管理端容器一直如此：日志里只看得到
    uvicorn 的访问日志、alembic 的迁移日志，以及应用自己的 WARNING。

    这对「provider 登录失败率巡检」这类观测是致命的：失败率的 INFO 汇总看不见，
    只剩超阈值的 WARNING。修法是在 **lifespan 里**补一次 basicConfig——
    lifespan 跑在 uvicorn 的日志配置**之后**，所以这次配置不会再被 dictConfig
    清掉（容器入口里提前配是会被清掉的）。
    """
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=logging.INFO)
    if root.level > logging.INFO:
        root.setLevel(logging.INFO)


async def _rotation_loop() -> None:
    """每小时执行一次 30 天超级管理员密码轮换。"""
    while True:
        try:
            async with AdminSessionLocal() as db:
                count = await rotate_expired_super_admins(db)
            if count:
                logger.info("已轮换 %s 个平台超级管理员密码", count)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("平台超级管理员密码轮换失败")
        await asyncio.sleep(3600)


async def _init_studio_tools() -> bool:
    """启动期探活 studio，决定「studio 代码执行类工具」是否上架（V4.23）。

    管理端要和客户端进程**同一份判断**：客户端那边 studio 可用才把
    ``skill_exec`` / ``run_code`` 注册进注册表，所以工具配置页与智能体保存期
    也必须按同一份事实来——否则会出现「后台能选、客户端跑不了」的哑配置。

    与客户端不同的是：这里**不因为 studio 不可达而启动失败**。管理端只用来
    上架与配置工具，studio 挂了也得能打开后台；部署问题由客户端的
    ``STUDIO_EXEC_REQUIRED=true`` 暴露。

    Returns:
        studio 是否可用（= 可选工具已注册进 ``TOOL_REGISTRY``）。
    """
    try:
        enabled = await init_studio()
    except StudioStartupError as exc:
        logger.warning("studio 不可用，代码执行类工具在管理端暂不可选：%s", exc)
        enabled = False
    set_optional_tools_enabled(enabled)
    return enabled


@asynccontextmanager
async def lifespan(_: LudicApp):
    """初始化 owner、registry/Casbin，启动密码轮换任务，并探活 studio。"""
    _ensure_app_logging()
    async with AdminSessionLocal() as db:
        initial_password = await ensure_owner_super_admin(db)
        if initial_password is not None:
            logger.warning(
                "首次安装已创建平台超级管理员 superAdmin；"
                "初始密码仅本次日志输出：%s",
                initial_password,
            )
        await seed_registry(db)
        await casbin_service.refresh(db, force=True)
    task = asyncio.create_task(_rotation_loop())
    # 管理端也有自己的 OAuth 登录事务表（管理库，与客户端主库分开）。
    # 它同时是失败限频的计数来源，不清理就会一直涨。
    start_attempt_cleanup(AdminSessionLocal)
    # studio 代码执行类工具（V4.23）：探活决定「skill_exec / run_code」是否
    # 上架。不因为它失败而拒绝启动（见 :func:`_init_studio_tools` 的说明）。
    try:
        await _init_studio_tools()
    except Exception:  # noqa: BLE001 - 探活失败只是让这几样工具不可选
        logger.exception("管理端初始化 studio 工具失败")
        set_optional_tools_enabled(False)
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await stop_attempt_cleanup()
        await close_studio_client()
        await dispose_admin_engine()


async def _notify_password(**kwargs):
    """把密码通知转发到当前生效的发送器。

    路由模块不能反向 import 本模块（会成环），所以密码发送器挂在应用
    对象上，由路由在调用时取。转发而不是直接绑定，是为了让
    ``notify_password`` 这个模块级名字在运行期被替换时依然生效。
    """
    return await notify_password(**kwargs)


app = LudicApp(lifespan=lifespan)
app.state.admin_password_sender = _notify_password


_CSP_BASE = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; "
    "script-src 'self'; connect-src 'self'; "
)


async def security_headers(request: Request, call_next):
    """给纯 JSON / 重定向的管理端响应加防嵌入与安全响应头。

    Python 只提供管理面 API、会话 Cookie、OAuth 重定向与 admin-ui 的 SSG
    静态文件，不再渲染任何页面；因此所有响应都不应被嵌入。
    """
    response: Response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if response.headers.get("content-type", "").startswith("text/html"):
        # admin-ui 的静态 HTML 壳自带 SvelteKit 的 CSP <meta>（用 hash 放行
        # 那段内联启动脚本）。响应头里再叠一份 script-src 'self' 会把启动脚本
        # 拦掉，所以这里只补 meta 里写不了的 frame-ancestors；完整策略以页面
        # 里的 meta 为准。
        policy = "frame-ancestors 'none'"
    else:
        policy = _CSP_BASE + "frame-ancestors 'none'"
    response.headers.setdefault("Content-Security-Policy", policy)
    return response


app.add_middleware(BaseHTTPMiddleware, dispatch=security_headers)

from services.admin_web import routes

# 既有测试从本模块导入这两个纯函数；页面层下线后仍保留导入点。
from services.admin_web.workflow_validation import (  # noqa: F401
    _definition_errors,
    _pydantic_message,
)

routes.register_all(app)

# 管理面遗留 API（FastAPI）：``/api/agents``、``/api/skills`` …
#
# 这批路由原本挂在**客户端服务**上。V4.11 把它们搬到这里：它们要读后台
# 身份与授权表，留在客户端服务里就会逼着客户端数据库账号保留管理域表的
# 权限，两边就又不独立了（见 services/admin_web/api_app.py）。
#
# 挂在最后：Starlette 首个匹配的路由胜出，所以 ``/admin/*`` 仍然归 Ludic
# 应用管，只有其余路径落到这个 FastAPI 应用。
from services.admin_web.api_app import api_app as _legacy_api_app

app.mount("/", _legacy_api_app)

