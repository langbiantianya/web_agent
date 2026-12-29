"""管理端表单校验错误到字段级文案的映射（UX-03）。

校验失败时要**指出具体字段**，而不是丢一句通用提示。这里把 pydantic 的
:class:`ValidationError` 摊平成 ``{字段名: 文案}``，并为 MCP 的连接类异常
（传输方式、整数解析等）指定落点字段。

页面时代还有「保留已填值 + 一次性 nonce」的支撑（``form_state.py``）——
那套状态只服务于服务端渲染的页面；页面迁到 SvelteKit 之后校验错误直接
以 JSON 回到浏览器，它已经没有调用方，因此随之删除。
"""

from __future__ import annotations

from pydantic import ValidationError


def field_errors(exc: ValidationError) -> dict[str, str]:
    """把 pydantic 校验错误摊平成 ``{字段名: 错误码}``。

    值是 pydantic 的错误类型（``missing`` / ``string_too_short`` 一类**机器码**），
    面向用户的文案由前端 ``err.*`` 词典按当前语言渲染（P2 错误文案词典化）。

    只保留**第一条**错误：同一个字段报多条时，全列出来反而更难读。
    字段名取定位元组的最后一段——嵌套结构的字段（如
    ``extra_params`` 内部）统一归到顶层字段上。
    """
    errors: dict[str, str] = {}
    for item in exc.errors():
        location = item.get("loc") or ()
        if not location:
            continue
        name = str(location[-1])
        if name in errors:
            continue
        errors[name] = str(item.get("type") or "invalid_value")
    return errors


def _mcp_field_errors(
    exc: Exception, transport: str | None = None
) -> dict[str, str]:
    """把 MCP 表单的校验错误映射到字段（UX-03）。

    pydantic 的 :class:`ValidationError` 给出字段名；``ValueError`` 与
    :class:`McpTransportError` 是连接层面的问题，落在 ``url`` / ``command``
    两个字段之一——传输方式决定了哪个字段才是有效输入。

    Args:
        exc: 捕获到的异常。
        transport: 表单提交的传输方式（``stdio`` / ``http``）。连接失败时
            要把错误标在**真正生效的那个输入框**上：stdio 走 ``command``，
            http 走 ``url``。否则 stdio 注册失败会把错误落到被禁用隐藏的
            ``url`` 栏上，用户根本看不到错在哪（UX-33）。

    Returns:
        字段名到错误码的映射（前端 ``err.*`` 词典渲染文案）。
    """
    if isinstance(exc, ValidationError):
        errors = field_errors(exc)
        if errors:
            return errors
    code = str(exc)
    if code in {"url_required", "url_not_allowed_for_http"}:
        return {"url": "url_required"}
    if code in {"command_required", "command_not_allowed_for_stdio"}:
        return {"command": "command_required"}
    if code == "timeout_sec" or (
        isinstance(exc, ValueError) and "invalid literal for int" in code
    ):
        return {"timeout_sec": "timeout_invalid"}
    if transport == "stdio":
        return {"command": "stdio_start_failed"}
    if transport == "http":
        return {"url": "http_url_invalid"}
    return {"url": "connection_invalid"}


__all__ = ["field_errors", "_mcp_field_errors"]
