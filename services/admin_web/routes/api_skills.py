"""技能资源的 JSON API（V4.10，V4.25 扩展）。

技能比 Agent 多一层**修订历史**：每次更新都先把旧正文与资源快照写进
skill_revision，这样正文写坏了可以回滚。这条逻辑**只有一份**（见
skill_repo.add_revision 与 skill_api.snapshot），不在这里重写。

**仍然只有一份授权判定**：越权、CSRF、页面与组件权限都在
api_support.authorize 里，Python 侧唯一。

这里只管技能的增删改查；**技能包导入（zip）与资源上传 / 删除**在
api_skills_package.py（V4.25）——拆开是为了守住单文件 350 行的上限。
"""

from __future__ import annotations

from typing import Any

from ludic.web import Request
from pydantic import ValidationError

from app.core.skill_pack import compute_content_hash
from app.repo.agent_repo import agent_repo
from app.repo.skill_repo import skill_repo
from app.schemas.skill import SkillCreate, SkillUpdate
from services.admin_web.api_support import (
    ApiError,
    api_route,
    authorize,
    json_response,
    read_json_body,
)
from services.admin_web.audit import audit_principal_action
from services.admin_web.codegen import generate_code
from services.admin_web.listing import parse_list_params, search_term
from services.admin_web.skill_api import (
    COMPONENT_CODE,
    PAGE_CODE,
    detail_payload,
    field_errors,
    skill_payload,
    snapshot,
    tools_text,
)
from services.admin_web.skill_metadata import runtime_metadata


async def _code_taken(db: Any, code: str) -> bool:
    """该技能 code 是否已被占用（含已归档的：code 在库里是唯一键）。"""
    return (
        await skill_repo.get_by_code(db, code, include_deleted=True) is not None
    )


def register(app: Any) -> None:
    """把技能的 JSON API 挂到 app 上。"""

    @app.get("/admin/api/skills")
    @api_route
    async def api_skills_list(request: Request):
        """列出全部技能。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=False
        )
        try:
            params = parse_list_params(
                request, allowed_sorts=("name", "code", "created")
            )
            search = search_term(params.q)
            rows = await skill_repo.list(
                db,
                limit=params.size,
                offset=params.offset,
                search=search or None,
                sort=params.sort,
            )
            total = await skill_repo.count(db, search=search or None)
            bindings = await agent_repo.skill_binding_map(db)
            return json_response(
                {
                    "items": [
                        skill_payload(row, bindings.get(row.code, [])) for row in rows
                    ],
                    "total": total,
                    "page": {
                        "q": params.q,
                        "sort": params.sort,
                        "page": params.page,
                        "size": params.size,
                    },
                }
            )
        finally:
            await db.close()

    @app.get("/admin/api/skills/{code}")
    @api_route
    async def api_skills_get(code: str, request: Request):
        """取单个技能（含资源清单与运行档）。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=False
        )
        try:
            row = await skill_repo.get_by_code(db, code)
            if row is None:
                raise ApiError("missing", "技能不存在", status_code=404)
            return json_response({"item": await detail_payload(db, row)})
        finally:
            await db.close()

    @app.post("/admin/api/skills")
    @api_route
    async def api_skills_create(request: Request):
        """创建手动维护的技能。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            code = str(body.get("code") or "").strip()
            if not code:
                # V4.18：不填 code 就按名称生成一个（技能名 = code）。
                code = await generate_code(
                    str(body.get("name") or "").strip(),
                    prefix="skill",
                    exists=lambda candidate: _code_taken(db, candidate),
                )
            try:
                payload = SkillCreate(
                    code=code,
                    description=str(body.get("description") or ""),
                    license=str(body.get("license") or ""),
                    compatibility=str(body.get("compatibility") or ""),
                    allowed_tools=tools_text(body.get("allowedTools")),
                    body=str(body.get("body") or ""),
                    status=str(body.get("status") or "published"),
                    enabled=bool(body.get("enabled", True)),
                )
            except (TypeError, ValueError, ValidationError) as exc:
                raise ApiError(
                    "invalid_input",
                    "提交的字段不合法",
                    status_code=400,
                    field_errors=field_errors(exc),
                ) from exc
            if await skill_repo.get_by_code(db, payload.code, include_deleted=True):
                # 归档的技能也占着 code（code 唯一）：一并挡住，而不是让 insert
                # 撞唯一约束变成 500。
                raise ApiError("duplicate", "该技能 code 已存在", status_code=409)
            metadata = runtime_metadata(body, None) or {}
            row = await skill_repo.create(
                db,
                code=payload.code,
                name=payload.code,
                description=payload.description,
                license=payload.license,
                compatibility=payload.compatibility,
                metadata_=metadata,
                allowed_tools=payload.allowed_tools,
                body=payload.body,
                status=payload.status,
                enabled=1 if payload.enabled and payload.status == "published" else 0,
                origin="manual",
                content_hash=compute_content_hash(payload.body, []),
            )
            await audit_principal_action(
                db,
                principal,
                action="skill.create",
                target_type="skill",
                target_id=row.code,
            )
            await db.commit()
            return json_response({"item": await detail_payload(db, row)}, status_code=201)
        finally:
            await db.close()

    @app.put("/admin/api/skills/{code}")
    @api_route
    async def api_skills_update(code: str, request: Request):
        """更新技能内容，并把变更写入可回滚的修订表。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            existing = await skill_repo.get_by_code(db, code)
            if existing is None:
                raise ApiError("missing", "技能不存在", status_code=404)
            try:
                payload = SkillUpdate(
                    description=str(body.get("description") or ""),
                    # license / compatibility 是 V4.25 才进表单的：老调用方不传
                    # 就保持原值，不要把导入时带进来的值悄悄清空。
                    license=(
                        str(body.get("license") or "")
                        if "license" in body
                        else (existing.license or "")
                    ),
                    compatibility=(
                        str(body.get("compatibility") or "")
                        if "compatibility" in body
                        else (existing.compatibility or "")
                    ),
                    allowed_tools=tools_text(body.get("allowedTools")),
                    body=str(body.get("body") or ""),
                    status=str(body.get("status") or existing.status),
                    enabled=bool(body.get("enabled", bool(existing.enabled))),
                )
            except (TypeError, ValueError, ValidationError) as exc:
                raise ApiError(
                    "invalid_input",
                    "提交的字段不合法",
                    status_code=400,
                    field_errors=field_errors(exc),
                ) from exc
            bindings = await agent_repo.skill_binding_map(db)
            disables_active = bool(existing.enabled) and (
                not payload.enabled or payload.status == "draft"
            )
            if code in bindings and disables_active:
                raise ApiError(
                    "in_use",
                    "该技能正被智能体引用，不能停用或转草稿",
                    status_code=409,
                )
            resources = await skill_repo.list_resources(db, existing.id)
            await snapshot(db, existing, principal.username, "admin web update")
            fields = payload.model_dump(exclude_unset=True)
            fields["enabled"] = (
                1 if fields["enabled"] and fields["status"] == "published" else 0
            )
            metadata = runtime_metadata(body, existing.metadata_)
            if metadata is not None:
                fields["metadata_"] = metadata
            fields["content_hash"] = compute_content_hash(
                payload.body or "",
                [(item.path, item.content) for item in resources],
            )
            row = await skill_repo.update(db, code, fields)
            if row is None:
                raise ApiError("missing", "技能不存在", status_code=404)
            await audit_principal_action(
                db,
                principal,
                action="skill.update",
                target_type="skill",
                target_id=code,
            )
            await db.commit()
            return json_response({"item": await detail_payload(db, row)})
        finally:
            await db.close()

    @app.post("/admin/api/skills/{code}/archive")
    @api_route
    async def api_skills_archive(code: str, request: Request):
        """归档技能，保留资源与修订以便恢复。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            bindings = await agent_repo.skill_binding_map(db)
            if code in bindings:
                raise ApiError(
                    "in_use", "该技能正被智能体引用，不能归档", status_code=409
                )
            if not await skill_repo.soft_delete(db, code):
                raise ApiError("missing", "技能不存在", status_code=404)
            await audit_principal_action(
                db,
                principal,
                action="skill.archive",
                target_type="skill",
                target_id=code,
            )
            await db.commit()
            return json_response({"ok": True})
        finally:
            await db.close()
