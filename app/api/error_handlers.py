"""统一错误响应（设计文档 §8）。

客户端服务与管理服务**共用**同一套错误形状：``{code, message, data}``。

为什么抽出来：管理服务里除了 Ludic 页面，还挂着一批 FastAPI 路由（管理面
遗留 API）。两边的错误体必须一致——前端只需要一套解析逻辑，而管理端
SvelteKit 也按这套形状读错误。抽成模块后，两边注册的是**同一份实现**，
不会各自漂移。
"""

from __future__ import annotations

import logging

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.errors import AppError

logger = logging.getLogger(__name__)


def safe_errors(exc: RequestValidationError) -> list[dict]:
    """把 pydantic 的原始校验错误裁剪成可安全返回的精简结构。

    坑在这里：``exc.errors()`` 的每项除了 loc/msg/type，还带 ``input``（用户提交的
    原始值）和 ``ctx``。``input`` 里可能是 api_key、system_prompt 或整段对话正文——
    直接整体序列化就等于把敏感内容回显给调用方，还容易连带进日志。所以这里用
    白名单只取三个定位字段，而不是把整个 dict 透传出去。

    ``loc`` 里的 ``body`` / ``query`` 等键不是字符串，统一 ``str()`` 掉，避免
    JSON 序列化时出现意外类型。

    Args:
        exc: FastAPI 的 ``RequestValidationError``。

    Returns:
        每项含 loc / msg / type 的 dict 列表。
    """
    out = []
    for err in exc.errors():
        out.append(
            {
                "loc": [str(x) for x in err.get("loc", ())],
                "msg": err.get("msg", ""),
                "type": err.get("type", ""),
            }
        )
    return out


def register_error_handlers(app) -> None:
    """给应用注册统一错误处理器。

    Args:
        app: FastAPI 应用（或任何支持 ``exception_handler`` 的应用对象）。
    """

    @app.exception_handler(AppError)
    async def _app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        """领域异常 → 设计文档 §8 的错误码约定（400/401/404/409/410）。"""
        body: dict = {"code": exc.code, "message": exc.message}
        if exc.data:
            body["data"] = exc.data
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        """请求参数/请求体校验失败 → 统一 400 响应体。

        FastAPI 默认返回 422，这里改判 400 以对齐设计文档 §8 的错误码约定，让
        「客户端参数有问题」和「请求不合法」不再分裂成两种状态码。
        """
        return JSONResponse(
            status_code=400,
            content={
                "code": "bad_request",
                "message": "请求参数校验失败",
                "data": {"errors": safe_errors(exc)},
            },
        )

    @app.exception_handler(Exception)
    async def _unhandled_error_handler(_: Request, exc: Exception) -> JSONResponse:
        """未捕获异常 → 统一 500 响应体（审查 I17）。

        模块契约要求客户端与管理服务共用 ``{code, message}`` 形状，但 FastAPI
        默认对未捕获异常返回 ``{"detail": "Internal Server Error"}``。这里补上
        兜底：日志里留完整异常便于排障，响应体只返回稳定错误码与通用文案，
        **不泄漏堆栈或异常内容**。
        """
        logger.error("未捕获异常：%s", exc, exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={"code": "internal_error", "message": "服务内部错误"},
        )


__all__ = ["register_error_handlers", "safe_errors"]
