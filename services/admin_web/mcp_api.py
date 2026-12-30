"""MCP 服务器的 JSON 形状与错误映射（V4.10）。

管理面 JSON API 的形状与错误翻译集中在这里，避免「同一个字段在不同端点
报不同的名字」。
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.core.crypto import encrypt
from app.repo.mcp_repo import mcp_server_repo, mcp_tool_repo
from app.schemas.mcp import McpServerCreate, McpServerUpdate
from services.admin_web.api_support import ApiError
from services.admin_web.form_errors import _mcp_field_errors

#: 页面与组件权限码。
PAGE_CODE = "mcp"
EDITOR_COMPONENT = "mcp_editor"
REFRESH_COMPONENT = "mcp_refresh"


def text_list(raw: Any) -> Any:
    """把「字符串列表」字段归一。

    API 调用方与旧前端传数组；页面上的文本框传「每行一个」的字符串。
    两种都收，其余类型原样交给 pydantic 报字段错误。

    Args:
        raw: 请求体里的原始值。

    Returns:
        归一后的列表（或原样返回，交给 pydantic 拒绝）。
    """
    if isinstance(raw, str):
        return [line.strip() for line in raw.splitlines() if line.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    return raw


def encrypt_map(values: dict[str, str] | None) -> dict[str, str]:
    """把 ``{键: 明文}`` 变成 ``{键: 密文}``（空映射即清空）。

    与 ``agent.api_key_cipher`` 同一套 Fernet：库里的 env / headers 值一律密文。

    Args:
        values: 明文键值对，或 None。

    Returns:
        密文键值对；空入参返回空字典。
    """
    if not values:
        return {}
    return {key: encrypt(value) for key, value in values.items()}


def _plain_map(raw: Any) -> Any:
    """凭据映射字段：空映射当「没配」，其余原样交给 pydantic 校验。"""
    return raw or None


def create_payload(code: str, body: dict[str, Any]) -> McpServerCreate:
    """把创建请求体整理成经过 pydantic 校验的创建载荷。

    Args:
        code: 已经解析好的服务器 code（缺省时由路由生成）。
        body: 请求体。

    Returns:
        :class:`McpServerCreate`。

    Raises:
        ValidationError: 字段不合法（由路由翻译成 400）。
    """
    return McpServerCreate(
        code=code,
        name=str(body.get("name") or ""),
        transport=str(body.get("transport") or "http"),
        url=str(body.get("url") or "") or None,
        command=str(body.get("command") or "") or None,
        args=text_list(body.get("args")),
        env=_plain_map(body.get("env")),
        headers=_plain_map(body.get("headers")),
        allow_tools=(
            text_list(body.get("allowTools"))
            if body.get("allowTools") is not None
            else None
        ),
        timeout_sec=int(body.get("timeoutSec") or 30),
        enabled=True,
    )


def update_fields(
    existing: Any, body: dict[str, Any]
) -> tuple[McpServerUpdate, dict[str, Any], bool]:
    """整理更新请求体。

    部分更新：没传的端点字段沿用库里已有的值——只改「名字」的请求不该因为
    「没带 URL」而被判成配置不合法。

    Args:
        existing: 库里已有的服务器行。
        body: 请求体。

    Returns:
        ``(payload, updates, invalidates_tools)``：校验过的更新载荷、真正写库
        的字段（凭据已加密），以及「连接或工具目录是否变了」。

    Raises:
        ValidationError: 字段不合法（由路由翻译成 400）。
    """
    command = (
        (str(body.get("command") or "") or None)
        if "command" in body
        else existing.command
    )
    url = (str(body.get("url") or "") or None) if "url" in body else existing.url
    # 没传 args 就沿用库里的；传了（含空）就以请求为准，交给 pydantic 校验。
    args_input = (
        text_list(body.get("args")) if "args" in body else list(existing.args or [])
    )
    payload = McpServerUpdate(
        name=str(body.get("name") or existing.code),
        timeout_sec=int(body.get("timeoutSec") or 30),
        command=command,
        args=args_input,
        env=_plain_map(body.get("env")) if "env" in body else None,
        url=url,
        headers=_plain_map(body.get("headers")) if "headers" in body else None,
        allow_tools=(
            text_list(body.get("allowTools")) if "allowTools" in body else None
        ),
    )
    args = list(payload.args or [])
    updates: dict[str, Any] = {
        "name": payload.name,
        "timeout_sec": payload.timeout_sec,
        "command": payload.command,
        "args": args,
        "url": payload.url,
    }
    if "env" in body:
        updates["env"] = encrypt_map(payload.env)
    if "headers" in body:
        updates["headers"] = encrypt_map(payload.headers)
    if "allowTools" in body:
        updates["allow_tools"] = payload.allow_tools or []
    invalidates_tools = (
        payload.command != existing.command
        or args != list(existing.args or [])
        or payload.url != existing.url
        or "env" in body
        or "headers" in body
        or (
            "allowTools" in body
            and (payload.allow_tools or []) != list(existing.allow_tools or [])
        )
    )
    return payload, updates, invalidates_tools


def server_payload(
    row: Any,
    *,
    tool_count: int = 0,
    used_by: list[str] | None = None,
) -> dict[str, Any]:
    """把 MCP 服务器行整理成前端形状（不含任何凭据值）。

    ``env`` / ``headers`` 里装的就是凭据，所以只回显**键名**，不回显值。
    """
    return {
        "code": row.code,
        "name": row.name,
        "transport": row.transport,
        "command": row.command or "",
        "args": list(row.args or []),
        "url": row.url or "",
        "allowTools": list(row.allow_tools or []),
        "envKeys": sorted((row.env or {}).keys()),
        "headerKeys": sorted((row.headers or {}).keys()),
        "timeoutSec": row.timeout_sec,
        "enabled": bool(row.enabled),
        "toolCount": tool_count,
        "usedBy": list(used_by or []),
        "createdAt": row.created_at.isoformat() if row.created_at else None,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
    }


async def detail_payload(db: Any, row: Any) -> dict[str, Any]:
    """把一行服务器整理成「带工具数与引用者」的完整形状。

    列表、详情与**所有写操作**的响应都走这里：写侧此前直接回
    ``server_payload(row)``，``toolCount`` 永远是 0、``usedBy`` 永远是空——
    刷新完目录再改个名字，响应就把「4 个工具」说成 0 个，前端只能靠再拉一次
    列表兜底。

    Args:
        db: 请求级会话。
        row: ``McpServer`` 行。

    Returns:
        前端形状的字典。
    """
    tools = await mcp_tool_repo.list_by_server(db, row.id)
    used_by = await mcp_server_repo.agents_using(db, row)
    return server_payload(row, tool_count=len(tools), used_by=used_by)


def invalid_error(exc: Exception, transport: str) -> ApiError:
    """把校验失败翻译成带字段级错误的 API 错误。"""
    if isinstance(exc, ValidationError):
        errors: dict[str, str] = {}
        for item in exc.errors():
            errors.setdefault(
                str((item.get("loc") or ("form",))[-1]), item.get("msg") or "字段不合法"
            )
        return ApiError(
            "invalid_input", "提交的字段不合法", status_code=400, field_errors=errors
        )
    return ApiError(
        "invalid_input",
        "提交的字段不合法",
        status_code=400,
        field_errors=_mcp_field_errors(exc, transport),
    )