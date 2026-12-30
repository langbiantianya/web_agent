"""MCP 服务器资源的 JSON API —— 写侧（V4.10）。

创建、更新、启停、刷新工具目录与删除。

**两个组件权限**：编辑用 ``mcp_editor``，刷新工具目录用 ``mcp_refresh``。
分开是有意的——刷新会真的连上 MCP 服务器并改写工具快照，权限应当比「改个
名字」更严。
"""

from __future__ import annotations

from typing import Any

from ludic.web import Request
from pydantic import ValidationError

from app.core.mcp.catalog import McpCatalogError, refresh_catalog
from app.core.mcp.manager import mcp_manager
from app.core.mcp.transport import McpTransportError
from app.repo.mcp_repo import mcp_server_repo, mcp_tool_repo
from services.admin_web.api_support import (
    ApiError,
    api_route,
    authorize,
    json_response,
    parse_enabled,
    read_json_body,
)
from services.admin_web.audit import audit_principal_action
from services.admin_web.codegen import generate_code
from services.admin_web.deletion import record_deletion
from services.admin_web.mcp_api import (
    EDITOR_COMPONENT,
    PAGE_CODE,
    REFRESH_COMPONENT,
    create_payload,
    detail_payload,
    encrypt_map,
    invalid_error,
    update_fields,
)
from services.admin_web.mcp_operations import validate_mcp_connection

_VALIDATION_ERRORS = (
    McpTransportError,
    TypeError,
    ValueError,
    ValidationError,
)


async def _code_taken(db: Any, code: str) -> bool:
    """该 MCP 服务器 code 是否已被占用。"""
    return await mcp_server_repo.get_by_code(db, code) is not None


def register(app: Any) -> None:
    """把 MCP 的写操作 JSON API 挂到 app 上。"""

    @app.post("/admin/api/mcp")
    @api_route
    async def api_mcp_create(request: Request):
        """注册一台 MCP 服务器。"""
        db, principal, _csrf = await authorize(
            request,
            page_code=PAGE_CODE,
            component_code=EDITOR_COMPONENT,
            write=True,
        )
        try:
            body = await read_json_body(request)
            transport = str(body.get("transport") or "http")
            code = str(body.get("code") or "").strip()
            if not code:
                # V4.18：不填 code 就按名称生成一个。
                code = await generate_code(
                    str(body.get("name") or "").strip(),
                    prefix="mcp",
                    exists=lambda candidate: _code_taken(db, candidate),
                )
            try:
                payload = create_payload(code, body)
                await validate_mcp_connection(
                    payload.transport, command=payload.command, url=payload.url
                )
            except _VALIDATION_ERRORS as exc:
                raise invalid_error(exc, transport) from exc
            if await mcp_server_repo.get_by_code(db, payload.code):
                raise ApiError("duplicate", "该 MCP 服务器 code 已存在", status_code=409)
            row = await mcp_server_repo.create(
                db,
                code=payload.code,
                name=payload.name or payload.code,
                transport=payload.transport,
                command=payload.command,
                args=payload.args,
                env=encrypt_map(payload.env),
                url=payload.url,
                headers=encrypt_map(payload.headers),
                allow_tools=payload.allow_tools,
                timeout_sec=payload.timeout_sec,
                auth_type="none",
                enabled=1,
            )
            await audit_principal_action(
                db,
                principal,
                action="mcp.create",
                target_type="mcp_server",
                target_id=row.code,
            )
            await db.commit()
            return json_response(
                {"item": await detail_payload(db, row)}, status_code=201
            )
        finally:
            await db.close()

    @app.put("/admin/api/mcp/{code}")
    @api_route
    async def api_mcp_update(code: str, request: Request):
        """更新 MCP 连接的名称、端点、命令或超时。"""
        db, principal, _csrf = await authorize(
            request,
            page_code=PAGE_CODE,
            component_code=EDITOR_COMPONENT,
            write=True,
        )
        try:
            body = await read_json_body(request)
            existing = await mcp_server_repo.get_by_code(db, code)
            if existing is None:
                raise ApiError("missing", "MCP 服务器不存在", status_code=404)
            try:
                payload, updates, invalidates_tools = update_fields(existing, body)
                await validate_mcp_connection(
                    existing.transport, command=payload.command, url=payload.url
                )
            except _VALIDATION_ERRORS as exc:
                raise invalid_error(exc, existing.transport) from exc
            # 端点没变时，不要把未传的字段也写回库。
            if invalidates_tools and await mcp_server_repo.agents_using(
                db, existing
            ):
                raise ApiError(
                    "in_use",
                    "该 MCP 服务器正被智能体引用，不能改端点",
                    status_code=409,
                )
            row = await mcp_server_repo.update(db, code, updates)
            if row is None:
                raise ApiError("missing", "MCP 服务器不存在", status_code=404)
            if invalidates_tools:
                # 工具快照与活连接描述的都是旧配置，必须一起失效。
                await mcp_tool_repo.replace_for_server(db, existing.id, [])
                await mcp_manager.close_server(code)
            await audit_principal_action(
                db,
                principal,
                action="mcp.update",
                target_type="mcp_server",
                target_id=code,
            )
            await db.commit()
            return json_response({"item": await detail_payload(db, row)})
        finally:
            await db.close()

    @app.post("/admin/api/mcp/{code}/toggle")
    @api_route
    async def api_mcp_toggle(code: str, request: Request):
        """切换 MCP 服务器的启用状态。"""
        db, principal, _csrf = await authorize(
            request,
            page_code=PAGE_CODE,
            component_code=EDITOR_COMPONENT,
            write=True,
        )
        try:
            body = await read_json_body(request)
            existing = await mcp_server_repo.get_by_code(db, code)
            if existing is None:
                raise ApiError("missing", "MCP 服务器不存在", status_code=404)
            enabled = parse_enabled(body)
            if (
                existing.enabled
                and not enabled
                and await mcp_server_repo.agents_using(db, existing)
            ):
                raise ApiError(
                    "in_use",
                    "该 MCP 服务器正被智能体引用，不能停用",
                    status_code=409,
                )
            row = await mcp_server_repo.update(
                db, code, {"enabled": 1 if enabled else 0}
            )
            if row is None:
                raise ApiError("missing", "MCP 服务器不存在", status_code=404)
            if not enabled:
                await mcp_manager.close_server(code)
            await audit_principal_action(
                db,
                principal,
                action="mcp.toggle",
                target_type="mcp_server",
                target_id=code,
                detail={"enabled": bool(row.enabled)},
            )
            await db.commit()
            return json_response({"item": await detail_payload(db, row)})
        finally:
            await db.close()

    @app.post("/admin/api/mcp/{code}/refresh")
    @api_route
    async def api_mcp_refresh(code: str, request: Request):
        """刷新 MCP 工具目录快照。

        刷新会真的连上 MCP 服务器，可能长时间不返回；因此它用的是**另一个
        组件权限**（``mcp_refresh``），比「改个名字」更严。
        """
        db, principal, _csrf = await authorize(
            request,
            page_code=PAGE_CODE,
            component_code=REFRESH_COMPONENT,
            write=True,
        )
        try:
            server = await mcp_server_repo.get_by_code(db, code)
            if server is None:
                raise ApiError("missing", "MCP 服务器不存在", status_code=404)
            try:
                result = await refresh_catalog(db, server=server)
            except McpCatalogError as exc:
                raise ApiError(
                    "mcp_tools_in_use"
                    if exc.reason == "tools_in_use"
                    else "mcp_unreachable",
                    "工具目录刷新失败",
                    status_code=409,
                ) from exc
            await audit_principal_action(
                db,
                principal,
                action="mcp.refresh",
                target_type="mcp_server",
                target_id=code,
                detail={"imported": len(result.imported)},
            )
            await db.commit()
            return json_response({"ok": True, "imported": list(result.imported)})
        finally:
            await db.close()

    @app.delete("/admin/api/mcp/{code}")
    @api_route
    async def api_mcp_delete(code: str, request: Request):
        """删除 MCP 服务器及其工具快照。"""
        db, principal, _csrf = await authorize(
            request,
            page_code=PAGE_CODE,
            component_code=EDITOR_COMPONENT,
            write=True,
        )
        try:
            existing = await mcp_server_repo.get_by_code(db, code)
            if existing is None:
                raise ApiError("missing", "MCP 服务器不存在", status_code=404)
            if await mcp_server_repo.agents_using(db, existing):
                raise ApiError(
                    "in_use",
                    "该 MCP 服务器正被智能体引用，不能删除",
                    status_code=409,
                )
            entry = await record_deletion(
                db,
                resource_type="mcp_server",
                row=existing,
                actor_kind=principal.kind,
                actor_id=principal.principal_id,
                actor_username=principal.username,
            )
            if not await mcp_server_repo.delete(db, code):
                raise ApiError("missing", "MCP 服务器不存在", status_code=404)
            await mcp_manager.close_server(code)
            await audit_principal_action(
                db,
                principal,
                action="mcp.delete",
                target_type="mcp_server",
                target_id=code,
            )
            await db.commit()
            return json_response({"ok": True, "undoId": entry.id})
        finally:
            await db.close()