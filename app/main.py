"""FastAPI 应用工厂（设计文档 §10 main.py）。

生命周期：
- 启动：扫描遗留 running run 标为 error（设计文档 §9）→ 进程崩溃后不会留下
  「永远 running」的死 run；
- 关闭：取消后台 run 任务、冲刷所有未落库事件、关闭连接池。
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from fastapi.middleware.cors import CORSMiddleware
from redis.exceptions import RedisError

from app import __version__
from app.api.error_handlers import register_error_handlers
from app.api.router import client_router
from app.api.routes import client_ui
from app.config.db import dispose_engine
from app.config.settings import settings
from app.core.body_limit import BodySizeLimitMiddleware
from app.core.approval_timeout import (
    expire_due_approvals,
    start_approval_timeout_monitor,
    stop_approval_timeout_monitor,
)
from app.core.checkpoint import (
    cleanup_orphan_checkpoints,
    close_checkpointer,
    init_checkpointer,
    start_checkpoint_cleanup,
)

from app.core.mcp.manager import mcp_manager
from app.core.orchestrator import get_orchestrator, recover_stale_runs
from app.core.oauth_login_guard import (
    cleanup_expired_oauth_attempts,
    start_attempt_cleanup,
    stop_attempt_cleanup,
)
from app.core.redis_client import (
    connect_redis,
    disconnect_redis,
    instance_id,
    redis_search_available,
    redis_is_enabled,
    redact_url,
)
from app.core.sensitive import init_filter
from app.core.studio import (
    StudioStartupError,
    close_studio_client,
    init_studio,
)
from app.core.tool_audit import (
    cleanup_expired_tool_audits,
    start_tool_audit_cleanup,
    stop_tool_audit_cleanup,
)
from app.core.trace import (
    current_traceparent,
    reset_traceparent,
    set_traceparent,
)
from app.core.tools import set_optional_tools_enabled

logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)



@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期钩子（FastAPI lifespan）：启动善后 + 关闭收尾。

    **启动**：先把敏感词过滤模型加载好（读不出来直接启动失败）→ 启用 Redis 时
    建立连接（连不上直接启动失败，不静默降级）→ 调 :func:`recover_stale_runs` 把
    上次进程遗留的 running/pending run 统一标成 error。

    **关闭**：先 ``orchestrator.shutdown()``（取消后台 run 任务并等待收尾、
    冲刷内存里尚未落库的事件、关闭 LLM 客户端与 hub），再 ``disconnect_redis()``，
    最后 ``dispose_engine()`` 关连接池。顺序不能反：还在写的任务需要连接可用
    来落库，而 Redis 的 pump 任务需要 Redis 还活着才能干净退出。

    **每一步关闭都独立 try**：以前这几步是平铺的，任何一步抛异常都会让**后面
    的步骤全部跳过**——关停时 ``close_checkpointer`` 抛了，Redis 连接与连接池
    就都泄漏了。关停期的异常不该影响其余资源的释放，所以逐个兜住、逐个记日志。

    **启动失败要回滚**：启动阶段已经建立的资源（Redis 连接、checkpointer）不能
    因为后面某一步失败就悬着——进程还没退出，那些连接会一直占着。

    易踩的坑：启动阶段的**恢复**失败只记日志、不阻塞启动。数据库暂时不可用
    （例如迁移还没跑完）不应该让整个服务起不来，否则就是「恢复逻辑本身制造了
    新的启动故障」。**Redis 不可用、敏感词模型缺失、studio 不可达则相反**——
    必须让启动失败，否则会出现「服务能跑但内容没被过滤」「跨实例收不到事件」
    或「脚本执行能力看着有其实没有」这类**症状正常、行为已错**的分裂状态，
    比启动失败难查得多。
    """
    logger.info("%s v%s 启动中…", settings.app_name, __version__)

    try:
        # 敏感词前置过滤（V3.4）放在最前面：它只读一个本地模型文件，是所有启动
        # 检查里最便宜的一个——模型缺失就别急着连 Redis 了。
        try:
            init_filter()
        except Exception as exc:
            logger.error("敏感词过滤模型加载失败：%s", exc)
            raise

        # Redis 连接放在最前面：总线与回放源的单例在第一次使用前必须已就绪，
        # 否则会在某个请求里才炸，错误现场和真正的病因隔得很远。
        if redis_is_enabled():
            try:
                await connect_redis()
            except RedisError as exc:
                logger.error(
                    "Redis 连接失败（%s）：%s。单实例开发请设 REDIS_ENABLED=false。",
                    redact_url(settings.redis_url),
                    exc,
                )
                raise
            logger.info("已启用 Redis 后端，实例标识 %s", instance_id())
            if settings.checkpoint_enabled and not await redis_search_available():
                raise RuntimeError(
                    "REDIS_ENABLED=true 且 CHECKPOINT_ENABLED=true，但当前 Redis "
                    "不提供 RediSearch FT.* 命令。事件总线可使用普通 Redis；"
                    "审批暂停点请改用 Redis Stack，或显式设 "
                    "CHECKPOINT_ENABLED=false。"
                )

        # 审批暂停点（V3.1）。连不上就**直接失败**：没有 checkpointer 就没有「暂停」，
        # 审批节点会卡住不动，用户看到的是「一直在等审批」却永远等不到结果——
        # 那比启动失败难查得多。
        try:
            await init_checkpointer()
        except Exception as exc:
            logger.error("审批暂停点初始化失败：%s", exc)
            raise

        try:
            n = await recover_stale_runs()
            if n:
                logger.warning("已将 %s 个遗留 run 标记为 error", n)
        except Exception:  # pragma: no cover - 数据库暂时不可用时不阻塞启动
            logger.exception("启动时恢复遗留 run 失败（数据库可能尚未就绪）")

        # 启动恢复把崩溃前的 running run 标成 error 之后，再清掉 checkpointer
        # 里对应的暂停点。周期任务继续兜住删除失败与其它无主 thread。
        try:
            await cleanup_orphan_checkpoints()
        except Exception:  # pragma: no cover - 清理失败不阻塞启动
            logger.exception("启动时清理 checkpoint 孤儿失败")
        start_checkpoint_cleanup()
        try:
            await expire_due_approvals()
        except Exception:  # pragma: no cover - 超时巡检不阻塞启动
            logger.exception("启动时审批超时巡检失败")
        start_approval_timeout_monitor()
        mcp_manager.start_idle_reaper()
        try:
            await cleanup_expired_tool_audits()
        except Exception:  # pragma: no cover - 清理失败不阻塞启动
            logger.exception("启动时清理过期工具审计失败")
        start_tool_audit_cleanup()
        # OAuth 登录事务：既是限频的计数来源，也是 provider 故障监控的原始数据。
        # 不清理就会一直涨——既是数据泄漏，也是计数漂移到「所有人都被限」。
        try:
            await cleanup_expired_oauth_attempts()
        except Exception:  # pragma: no cover - 清理失败不阻塞启动
            logger.exception("启动时清理过期 OAuth 登录事务失败")
        start_attempt_cleanup()

        # studio 脚本执行（V4，§22.8.6）。配了地址但连不上 → **启动失败**：
        # studio 是部署的一个组成部分，它挂了说明部署不完整，让问题在部署时暴露，
        # 而不是等到用户的一次 run 里才炸。
        # 连不上且 STUDIO_EXEC_REQUIRED=false 时不注册 skill_exec——模型看不见它、
        # 配置期也拒，不会留下「配了但调不通」的哑配置。
        try:
            studio_enabled = await init_studio()
        except StudioStartupError as exc:
            logger.error("studio 不可用：%s", exc)
            raise
        if studio_enabled:
            await _audit_skill_runtime()
        set_optional_tools_enabled(studio_enabled)
    except BaseException:
        # 启动失败：把已经建立的资源回滚掉，别让它们悬到进程退出
        logger.exception("启动失败，回滚已建立的资源")
        await _close_resources()
        raise

    yield
    logger.info("正在关闭…")
    await _close_resources()
    logger.info("已关闭")


async def _audit_skill_runtime() -> None:
    """启动期对账：被 Agent 绑定的技能，在本部署能不能执行。

    为什么不在 ``init_studio`` 里做：它不碰数据库，只负责 studio 侧（版本、
    ``ready``、能力）。技能侧要查库，放在这里、等数据库可用之后。

    **数据库暂时不可用不阻塞启动**（与 ``recover_stale_runs`` 同口径）；
    但如果数据库是好的、只是技能配置错了，那就必须启动失败——配置错了应该在
    部署时暴露，而不是等模型第一次调用。

    Raises:
        StudioStartupError: 有技能声明 isolated，但本部署跑不了，且
            ``studio_exec_required`` 为真。
    """
    from app.config.db import SessionLocal
    from app.core.skill_runtime import audit_skill_runtime_bindings
    from app.core.studio import get_studio_client

    client = get_studio_client()
    if client is None or client.health_info is None:
        return
    try:
        async with SessionLocal() as db:
            await audit_skill_runtime_bindings(
                db,
                client.health_info,
                required=settings.studio_exec_required,
            )
    except StudioStartupError:
        raise
    except Exception:  # pragma: no cover - 数据库暂时不可用时不阻塞启动
        logger.exception("启动期技能运行档审计失败（数据库可能尚未就绪）")


async def _close_resources() -> None:
    """逐步关闭各项资源，**每一步独立 try**：一步失败不该让后面的步骤被跳过。

    顺序不能反：还在写的任务需要连接可用来落库，而 Redis 的 pump 任务需要
    Redis 还活着才能干净退出。

    关停期的异常一律吞掉并记日志——关停过程不该把异常抛给 ASGI 服务器，那会
    在已经准备好的响应上再叠一个错误，掩盖真正的关停问题。
    """
    steps = (
        ("编排器", get_orchestrator().shutdown),
        # studio 通道排在编排器**之后**：编排器要取消还在跑的 run 任务，
        # 那些任务可能正在调 studio——通道先关了，调用会变成「连不上」。
        ("studio 连接", close_studio_client),
        ("MCP 连接", mcp_manager.shutdown),
        ("审批暂停点", close_checkpointer),
        ("审批超时巡检", stop_approval_timeout_monitor),
        ("工具审计清理", stop_tool_audit_cleanup),
        ("OAuth 登录事务清理", stop_attempt_cleanup),
        ("Redis 连接", disconnect_redis),
        ("数据库连接池", dispose_engine),
    )
    for name, closer in steps:
        try:
            await closer()
        except Exception:
            logger.exception("关闭%s失败（继续关闭其余资源）", name)


#: 非 HTML 响应（JSON / SSE / 文档）使用的安全响应头；HTML 由页面自带的
#: SvelteKit CSP meta 管完整策略，响应头只补 ``frame-ancestors``。
_CSP_BASE = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; "
    "script-src 'self'; connect-src 'self'; "
)


def create_app() -> FastAPI:
    """应用工厂：装配 CORS、路由与统一异常处理器。

    抽成工厂而非在模块顶层堆配置，是为了让测试能造多个互不干扰的实例。工厂
    只做装配，不含业务逻辑。

    **Python 不渲染任何前端页面**：客户端验证台（``services/client_ui``）
    构建成纯静态站点（SSG），由 :mod:`app.api.routes.client_ui` 在站点根
    路径下同源分发构建产物里的静态文件；管理端页面同样由 admin-web 同源
    分发 ``services/admin_ui`` 的静态产物。本进程只提供这些文件、
    ``/api/*`` 与文档端点。
    """
    app = FastAPI(
        title="多 Agent 协作服务",
        version=__version__,
        description=(
            "通过 MySQL 动态配置 Agent 与 Workflow，多 Agent 协作产出结果；"
            "SSE 流式输出，支持心跳保活与断线续传。"
        ),
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # 请求体上限先挂（它在外层），CORS 后挂（它更外层）——这样 413 响应也带得上
    # CORS 头，前端才读得到错误体而不是一个「跨域失败」。
    #
    # 技能上传路径有专属上限（V4，§22.10），但**只对有效后台 Session 且具备
    # skill.write 的请求生效**：
    # 技能包导入与资源上传需要比全局 2 MB 更大的请求体，而无条件放宽等于给
    # 未认证的调用方开了一个 8 MB 的缓冲口。
    # 技能上传的大请求体额度随管理面路由一起搬到 admin-web；客户端服务
    # 这里不再有「后台提权」的概念（客户端不该读后台身份表）。
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_request_bytes,
    )
    app.add_middleware(
        CORSMiddleware,
        # 登录态走 Cookie，浏览器 CORS 不能再使用 ``*`` + credentials。默认
        # 只支持同源；跨域部署必须显式配置 AUTH_ALLOWED_ORIGINS。
        allow_origins=[origin.rstrip("/") for origin in settings.auth_allowed_origins],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Accel-Buffering"],
    )

    # 只挂**客户端域**的路由。管理面路由（Agent / Workflow / LLM / MCP /
    # Skill / 审计 / 供应商）挂在 admin-web 上——它们要读后台身份与授权表，
    # 留在客户端服务里会让客户端数据库账号不得不保留这些表的权限，
    # 两边就又不独立了（见 app/api/router.py 的模块说明）。
    app.include_router(client_router)

    @app.middleware("http")
    async def trace_context_middleware(request: Request, call_next):
        """接收并回写 W3C traceparent，供工具执行链路继续传播。"""
        incoming = request.headers.get("traceparent")
        token = set_traceparent(incoming)
        try:
            response = await call_next(request)
            response.headers["traceparent"] = current_traceparent() or ""
            return response
        finally:
            reset_traceparent(token)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        """给静态页面与 JSON 响应补防嵌入与安全响应头（与 admin-web 对齐）。

        客户端验证台是 SvelteKit 预渲染的静态 HTML 壳，页面自带 CSP ``<meta>``
        （用 hash 放行内联启动脚本）。响应头里再叠一份 ``script-src 'self'`` 会把
        启动脚本拦掉，所以 HTML 只补 meta 里写不了的 ``frame-ancestors``；完整
        策略以页面里的 meta 为准。
        """
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if response.headers.get("content-type", "").startswith("text/html"):
            policy = "frame-ancestors 'none'"
        else:
            policy = _CSP_BASE + "frame-ancestors 'none'"
        response.headers.setdefault("Content-Security-Policy", policy)
        return response

    # ------------------------------------------------------ 统一异常处理
    register_error_handlers(app)

    # client-ui 的静态站点最后注册：``/{path:path}`` 是兜底路由，注册早了
    # 会把上面的 API 路由与 FastAPI 文档端点全部吃掉。
    client_ui.register(app)

    return app


app = create_app()




