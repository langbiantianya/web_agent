"""技能包导入与资源上传的 JSON API（V4.25）。

从 api_skills.py 拆出来的一组「写内容」的端点：

- POST /admin/api/skills/import/preview —— 上传 zip **只看不存**：解出
  frontmatter / 正文 / 资源清单 / 风险提示 / 是否与已有技能撞码；
- POST /admin/api/skills/import —— 真正导入（overwrite=1 时整体替换同名技能，
  替换前先留修订快照）；
- POST   /admin/api/skills/{code}/resources —— 上传（或覆盖）一个资源：scripts/、
  references/、assets/ 下的文件；
- DELETE /admin/api/skills/{code}/resources?path=… —— 删一个资源。

zip 的防护（zip slip / 符号链接 / 条目数与体积 / 压缩比）全在
app.core.skill_import 里；这里只负责「读出来 → 落库 → 留痕」。
"""

from __future__ import annotations

from typing import Any

from ludic.web import Request

from app.core.skill_import import (
    SkillImportError,
    SkillPackage,
    extract_zip_safely,
    parse_skill_package,
)
from app.core.skill_pack import (
    MAX_RESOURCE_BYTES,
    MAX_SKILL_RESOURCE_BYTES,
    guess_mime_type,
    is_text_path,
)
from app.core.skill_paths import SkillPathError, validate_resource_path
from app.core.skill_risk import scan_skill_risks
from app.repo.agent_repo import agent_repo
from app.repo.skill_repo import skill_repo
from services.admin_web.api_support import (
    ApiError,
    api_route,
    authorize,
    json_response,
)
from services.admin_web.audit import audit_principal_action
from services.admin_web.skill_api import (
    COMPONENT_CODE,
    PAGE_CODE,
    detail_payload,
    form_flag,
    package_error,
    preview_payload,
    read_upload,
    rehash,
    snapshot,
)


def _read_package(data: bytes) -> SkillPackage:
    """解 zip + 解析成技能包，失败统一翻成 invalid_skill_package。"""
    try:
        return parse_skill_package(extract_zip_safely(data))
    except SkillImportError as exc:
        raise package_error(exc) from exc


def register(app: Any) -> None:
    """把技能包导入与资源管理的 JSON API 挂到 app 上。"""

    @app.post("/admin/api/skills/import/preview")
    @api_route
    async def api_skills_import_preview(request: Request):
        """解析上传的技能包 zip，只返回预览，不落库。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            form = await request.form()
            package = _read_package(await read_upload(form))
            preview = preview_payload(package)
            existing = await skill_repo.get_by_code(
                db, package.frontmatter.name, include_deleted=True
            )
            conflict = None
            if existing is not None:
                conflict = {
                    "code": existing.code,
                    "version": existing.version,
                    "status": existing.status or "published",
                    "enabled": bool(existing.enabled),
                    "origin": existing.origin or "manual",
                    "archived": existing.status == "archived",
                }
            preview["conflict"] = conflict
            return json_response(preview)
        finally:
            await db.close()

    @app.post("/admin/api/skills/import")
    @api_route
    async def api_skills_import(request: Request):
        """导入技能包：新建为草稿并停用；overwrite=1 时整体替换同名技能。

        导入是唯一一条内容来源不可信的入口，所以**默认落成草稿 + 停用**——
        管理员在页面上看过正文与风险提示，再自己发布启用。覆盖导入时：

        - 先给旧内容留一条修订快照（可回滚）；
        - 资源整体替换（旧的删掉，包里的写进来）；
        - 仍被智能体引用时保留它当前的发布 / 启用状态（不然等于顺手停用了
          线上技能）；没被引用、或本来是归档态，就落回草稿 + 停用。
        """
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            form = await request.form()
            data = await read_upload(form)
            overwrite = form_flag(form, "overwrite")
            package = _read_package(data)
            code = package.frontmatter.name
            frontmatter = package.frontmatter
            warnings = scan_skill_risks(package.body, package.resources)
            existing = await skill_repo.get_by_code(db, code, include_deleted=True)
            if existing is not None and not overwrite:
                raise ApiError(
                    "duplicate",
                    f"技能「{code}」已存在；要替换它请勾选「覆盖已有技能」后重新导入",
                    status_code=409,
                )

            created = existing is None
            if created:
                row = await skill_repo.create(
                    db,
                    code=code,
                    name=code,
                    description=frontmatter.description,
                    license=frontmatter.license,
                    compatibility=frontmatter.compatibility,
                    metadata_=dict(frontmatter.metadata or {}),
                    allowed_tools=frontmatter.allowed_tools,
                    body=package.body,
                    origin="import",
                    content_hash="",
                    status="draft",
                    enabled=0,
                )
                for path, content in package.resources:
                    await skill_repo.put_resource(
                        db,
                        row.id,
                        path,
                        content,
                        guess_mime_type(path),
                        1 if is_text_path(path) else 0,
                    )
                # 技能是刚建的（version=1），这里**不再自增**——修订快照按版本
                # 号唯一，再加一版就会撞 (skill_id, version)。
                row = await skill_repo.update(
                    db, code, {"content_hash": await rehash(db, row)}, bump_version=False
                )
                await snapshot(db, row, principal.username, "导入技能包")
            else:
                bindings = await agent_repo.skill_binding_map(db)
                await snapshot(db, existing, principal.username, "覆盖导入前的快照")
                fields: dict[str, Any] = {
                    "description": frontmatter.description,
                    "license": frontmatter.license,
                    "compatibility": frontmatter.compatibility,
                    "metadata_": dict(frontmatter.metadata or {}),
                    "allowed_tools": frontmatter.allowed_tools,
                    "body": package.body,
                    "origin": "import",
                }
                in_use = code in bindings
                if not in_use or existing.status == "archived":
                    fields["status"] = "draft"
                    fields["enabled"] = 0
                if existing.status == "archived":
                    fields["deleted_at"] = None
                for item in await skill_repo.list_resources(db, existing.id):
                    await skill_repo.delete_resource(db, existing.id, item.path)
                for path, content in package.resources:
                    await skill_repo.put_resource(
                        db,
                        existing.id,
                        path,
                        content,
                        guess_mime_type(path),
                        1 if is_text_path(path) else 0,
                    )
                fields["content_hash"] = await rehash(db, existing, body=package.body)
                row = await skill_repo.update(db, code, fields, bump_version=True)
                if row is None:  # pragma: no cover - 上面刚查过
                    raise ApiError("missing", "技能不存在", status_code=404)
                await snapshot(db, row, principal.username, "覆盖导入技能包")

            await audit_principal_action(
                db,
                principal,
                action="skill.import",
                target_type="skill",
                target_id=code,
                detail={"created": created, "resources": len(package.resources)},
            )
            await db.commit()
            return json_response(
                {
                    "item": await detail_payload(db, row),
                    "warnings": warnings,
                    "created": created,
                },
                status_code=201 if created else 200,
            )
        finally:
            await db.close()

    @app.post("/admin/api/skills/{code}/resources")
    @api_route
    async def api_skills_resource_put(code: str, request: Request):
        """上传（或覆盖）一个技能资源：multipart 的 path + file。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            skill = await skill_repo.get_by_code(db, code)
            if skill is None:
                raise ApiError("missing", "技能不存在", status_code=404)
            form = await request.form()
            try:
                path = validate_resource_path(str(form.get("path") or ""))
            except SkillPathError as exc:
                raise ApiError(
                    "invalid_input",
                    str(exc),
                    status_code=400,
                    field_errors={"path": "invalid_value"},
                ) from exc
            data = await read_upload(form)
            if len(data) > MAX_RESOURCE_BYTES:
                raise ApiError(
                    "payload_too_large",
                    f"单个资源超过 {MAX_RESOURCE_BYTES} 字节上限",
                    status_code=413,
                )
            others = await skill_repo.total_resource_bytes(
                db, skill.id, exclude_path=path
            )
            if others + len(data) > MAX_SKILL_RESOURCE_BYTES:
                raise ApiError(
                    "payload_too_large",
                    f"技能资源总量超过 {MAX_SKILL_RESOURCE_BYTES} 字节上限",
                    status_code=413,
                )
            await snapshot(db, skill, principal.username, f"写入资源 {path}")
            await skill_repo.put_resource(
                db,
                skill.id,
                path,
                data,
                guess_mime_type(path),
                1 if is_text_path(path) else 0,
            )
            row = await skill_repo.update(
                db, code, {"content_hash": await rehash(db, skill)}, bump_version=True
            )
            if row is None:  # pragma: no cover - 上面刚查过
                raise ApiError("missing", "技能不存在", status_code=404)
            await audit_principal_action(
                db,
                principal,
                action="skill.resource.put",
                target_type="skill",
                target_id=code,
                detail={"path": path, "sizeBytes": len(data)},
            )
            await db.commit()
            return json_response(
                {"item": await detail_payload(db, row)}, status_code=201
            )
        finally:
            await db.close()

    @app.delete("/admin/api/skills/{code}/resources")
    @api_route
    async def api_skills_resource_delete(code: str, request: Request):
        """删一个技能资源（路径走查询串 ?path=…）。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            skill = await skill_repo.get_by_code(db, code)
            if skill is None:
                raise ApiError("missing", "技能不存在", status_code=404)
            try:
                path = validate_resource_path(request.query_params.get("path") or "")
            except SkillPathError as exc:
                raise ApiError(
                    "invalid_input",
                    str(exc),
                    status_code=400,
                    field_errors={"path": "invalid_value"},
                ) from exc
            if await skill_repo.get_resource(db, skill.id, path) is None:
                raise ApiError("missing", "技能里没有这个资源", status_code=404)
            await snapshot(db, skill, principal.username, f"删除资源 {path}")
            await skill_repo.delete_resource(db, skill.id, path)
            row = await skill_repo.update(
                db, code, {"content_hash": await rehash(db, skill)}, bump_version=True
            )
            if row is None:  # pragma: no cover - 上面刚查过
                raise ApiError("missing", "技能不存在", status_code=404)
            await audit_principal_action(
                db,
                principal,
                action="skill.resource.delete",
                target_type="skill",
                target_id=code,
                detail={"path": path},
            )
            await db.commit()
            return json_response({"item": await detail_payload(db, row)})
        finally:
            await db.close()
