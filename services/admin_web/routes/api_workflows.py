"""工作流资源的 JSON API（V4.10 / 迁移完成）。

SvelteKit 管理端负责工作流列表、编辑页与完整画布。Python 侧只保留
JSON API：列表、详情、创建、更新（含图定义）、进入校验、启停、删除。
图定义校验仍复用 ``app.core.workflow_def`` 与 ``workflow_validation``，
前端不复制业务规则。
"""

from __future__ import annotations

from typing import Any

from ludic.web import Request
from pydantic import ValidationError

from app.core.workflow_templates import template_options
from app.repo.agent_repo import agent_repo
from app.repo.workflow_repo import workflow_repo
from services.admin_web.api_support import (
    ApiError,
    api_route,
    authorize,
    json_response,
    parse_enabled,
    read_json_body,
    tenant_of,
)
from services.admin_web.audit import audit_principal_action
from services.admin_web.common import as_bool, can_edit_resource
from services.admin_web.deletion import record_deletion
from services.admin_web.listing import parse_list_params, search_term
from services.admin_web.workflow_api_support import (
    JsonForm,
    ensure_workflow_not_orchestration,
    workflow_create_error,
    workflow_payload,
    workflow_update_errors,
)
from services.admin_web.workflow_save import (
    prepare_workflow_create,
    prepare_workflow_update,
)
from services.admin_web.workflow_validation import _definition_errors

PAGE_CODE = "workflows"
COMPONENT_CODE = "workflow_editor"


def register(app: Any) -> None:
    """把工作流的 JSON API 挂到 app 上。"""

    @app.get("/admin/api/workflows")
    @api_route
    async def api_workflows_list(request: Request):
        """列出工作流。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=False
        )
        try:
            params = parse_list_params(
                request, allowed_sorts=("name", "code")
            )
            search = search_term(params.q)
            rows = await workflow_repo.list(
                db,
                limit=params.size,
                offset=params.offset,
                search=search or None,
                sort=params.sort,
            )
            total = await workflow_repo.count(db, search=search or None)
            return json_response(
                {
                    "items": [workflow_payload(row) for row in rows],
                    "total": total,
                    "page": {
                        "q": params.q,
                        "sort": params.sort,
                        "page": params.page,
                        "size": params.size,
                    },
                    "options": {
                        "agents": [
                            {"code": row.code, "name": row.name}
                            for row in await agent_repo.list(
                                db,
                                only_enabled=True,
                                limit=500,
                                tenant_id=tenant_of(principal, request),
                            )
                        ],
                        # V4.16：常用 Agent 工作流模板。前端只拿展示信息，
                        # 创建时提交 ``templateId``，定义由后端展开并校验。
                        "templates": template_options(),
                    },
                }
            )
        finally:
            await db.close()

    @app.post("/admin/api/workflows/validate")
    @api_route
    async def api_workflows_validate(request: Request):
        """实时校验一份图定义，不写数据库。"""
        db, _principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            definition = body.get("definition")
            if not isinstance(definition, dict):
                return json_response(
                    {"ok": False, "errors": [{"message": "definition_required"}]},
                    status_code=400,
                )
            # 形状不对（nodes/edges 不是数组、元素不是对象）不再在这里另判：
            # ``_definition_errors`` 会走 ``collect_graph_issues`` 的清洗分支，
            # 给出与保存路径完全一致、且已本地化的逐条诊断（英文 locale 也是
            # 英文）。这里只挡「definition 连对象都不是」——那不是图，没有可
            # 定位的字段。
            locale = "en" if body.get("locale") == "en" else "zh-CN"
            errors = _definition_errors(definition, locale=locale)
            if not errors:
                return json_response({"ok": True})
            return json_response({"ok": False, "errors": errors})
        finally:
            await db.close()

    @app.get("/admin/api/workflows/{code}")
    @api_route
    async def api_workflows_get(code: str, request: Request):
        """取单个工作流（含图定义）、可用 Agent 与当前主体写权限。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=False
        )
        try:
            row = await workflow_repo.get_by_code(db, code)
            if row is None:
                raise ApiError("missing", "工作流不存在", status_code=404)
            agents = await agent_repo.list(
                db,
                only_enabled=True,
                limit=500,
                tenant_id=tenant_of(principal, request),
            )
            return json_response(
                {
                    "item": workflow_payload(row, include_definition=True),
                    "agents": [
                        {
                            "code": agent.code,
                            "name": agent.name,
                            "enabled": bool(agent.enabled),
                        }
                        for agent in agents
                    ],
                    "canWrite": await can_edit_resource(
                        db,
                        principal,
                        page_code=PAGE_CODE,
                        component_code=COMPONENT_CODE,
                    ),
                }
            )
        finally:
            await db.close()

    @app.post("/admin/api/workflows")
    @api_route
    async def api_workflows_create(request: Request):
        """新建工作流：按初始 Agent 生成单节点骨架，图交给画布。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            tenant_id = tenant_of(principal, request)
            payload, error = await prepare_workflow_create(
                db, JsonForm(body), tenant_id=tenant_id
            )
            if payload is None:
                raise workflow_create_error(error)
            if await workflow_repo.get_by_code(db, payload.code):
                raise ApiError("duplicate", "该工作流 code 已存在", status_code=409)
            row = await workflow_repo.create(
                db,
                code=payload.code,
                name=payload.name,
                description=payload.description,
                definition=payload.definition.model_dump(
                    by_alias=True, exclude_none=True
                ),
                enabled=1 if payload.enabled else 0,
            )
            await audit_principal_action(
                db,
                principal,
                action="workflow.create",
                target_type="workflow",
                target_id=row.code,
                tenant_id=principal.tenant_id,
            )
            await db.commit()
            return json_response({"item": workflow_payload(row)}, status_code=201)
        finally:
            await db.close()

    @app.put("/admin/api/workflows/{code}")
    @api_route
    async def api_workflows_update(code: str, request: Request):
        """更新工作流；带 ``definition`` 时同时校验并保存图定义。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            existing = await workflow_repo.get_by_code(db, code)
            if existing is None:
                raise ApiError("missing", "工作流不存在", status_code=404)
            locale = "en" if body.get("locale") == "en" else "zh-CN"
            if "enabled" in body and not as_bool(body.get("enabled")):
                # 被智能体绑为编排的工作流不能停用（V4.14）。
                await ensure_workflow_not_orchestration(db, code, disabling=True)
            field_errors = workflow_update_errors(body, locale=locale)
            if field_errors:
                return json_response(
                    {"ok": False, "errors": field_errors}, status_code=400
                )
            if "definition" in body:
                # 未提交的字段沿用现有值：只带 definition 的调用方不该把
                # 名称清空，也不该顺手把工作流停用。
                payload, errors = await prepare_workflow_update(
                    db,
                    JsonForm(
                        {
                            "name": body.get("name", existing.name),
                            "description": body.get(
                                "description", existing.description or ""
                            ),
                            "enabled": body.get("enabled", bool(existing.enabled)),
                            "definition": body.get("definition"),
                        }
                    ),
                    tenant_id=tenant_of(principal, request) or "default",
                    locale=locale,
                )
                if payload is None:
                    return json_response(
                        {"ok": False, "errors": errors}, status_code=400
                    )
                fields: dict[str, Any] = {
                    "name": payload.name,
                    "description": payload.description,
                    "enabled": 1 if payload.enabled else 0,
                    "definition": payload.definition.model_dump(
                        by_alias=True, exclude_none=True
                    ),
                }
            else:
                fields = {}
                if "name" in body:
                    fields["name"] = str(body.get("name") or "")
                if "description" in body:
                    fields["description"] = str(body.get("description") or "")
                if "enabled" in body:
                    # 用 as_bool 而不是 truthiness：JSON 里的 ``"false"`` /
                    # ``"0"`` 是真值，直接 if 会把停用写成启用。
                    fields["enabled"] = 1 if as_bool(body.get("enabled")) else 0
            row = await workflow_repo.update(db, code, fields)
            if row is None:
                raise ApiError("missing", "工作流不存在", status_code=404)
            await audit_principal_action(
                db,
                principal,
                action="workflow.update",
                target_type="workflow",
                target_id=code,
                tenant_id=principal.tenant_id,
            )
            await db.commit()
            return json_response({"ok": True, "item": workflow_payload(row)})
        finally:
            await db.close()

    @app.post("/admin/api/workflows/{code}/toggle")
    @api_route
    async def api_workflows_toggle(code: str, request: Request):
        """切换工作流的启用状态。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            enabled = parse_enabled(body)
            if not enabled:
                await ensure_workflow_not_orchestration(db, code, disabling=True)
            row = await workflow_repo.update(
                db, code, {"enabled": 1 if enabled else 0}
            )
            if row is None:
                raise ApiError("missing", "工作流不存在", status_code=404)
            await audit_principal_action(
                db,
                principal,
                action="workflow.toggle",
                target_type="workflow",
                target_id=code,
                tenant_id=principal.tenant_id,
                detail={"enabled": bool(row.enabled)},
            )
            await db.commit()
            return json_response({"item": workflow_payload(row)})
        finally:
            await db.close()

    @app.delete("/admin/api/workflows/{code}")
    @api_route
    async def api_workflows_delete(code: str, request: Request):
        """删除工作流。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            existing = await workflow_repo.get_by_code(db, code)
            if existing is None:
                raise ApiError("missing", "工作流不存在", status_code=404)
            await ensure_workflow_not_orchestration(db, code, disabling=False)
            entry = await record_deletion(
                db,
                resource_type="workflow",
                row=existing,
                actor_kind=principal.kind,
                actor_id=principal.principal_id,
                actor_username=principal.username,
            )
            if not await workflow_repo.delete(db, code):
                raise ApiError("missing", "工作流不存在", status_code=404)
            await audit_principal_action(
                db,
                principal,
                action="workflow.delete",
                target_type="workflow",
                target_id=code,
                tenant_id=principal.tenant_id,
            )
            await db.commit()
            return json_response({"ok": True, "undoId": entry.id})
        finally:
            await db.close()