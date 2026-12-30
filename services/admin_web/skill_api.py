"""技能管理面的共用辅助（V4.25 从 routes/api_skills.py 拆出）。

路由模块有 350 行上限，技能这块的形状整理、运行档合并与修订快照又同时被
「技能 CRUD」与「技能包 / 资源」两组路由用到，所以集中在这里，和
agent_api.py / mcp_api.py 一个路数。

这里没有路由，只有纯函数与「形状」：任何授权判定仍然只在 api_support.authorize。
"""

from __future__ import annotations

import hashlib
from typing import Any

from pydantic import ValidationError

from app.config.settings import settings
from app.core.skill_import import SkillImportError, SkillPackage
from app.core.skill_pack import compute_content_hash, guess_mime_type, is_text_path
from app.core.skill_risk import scan_skill_risks
from app.core.skill_runtime import (
    KEY_IMAGE,
    KEY_PROFILE,
    KEY_TIMEOUT,
    SkillRuntimeError,
    parse_skill_runtime,
)
from app.repo.agent_repo import agent_repo
from app.repo.skill_repo import skill_repo
from services.admin_web.api_support import ApiError

PAGE_CODE = "skills"
COMPONENT_CODE = "skill_editor"

#: 表单里运行档三项对应的 metadata 键（SKILL.md 里是扁平键，见 skill_runtime）。
_RUNTIME_KEYS = (KEY_PROFILE, KEY_IMAGE, KEY_TIMEOUT)


def split_tools(value: str | None) -> list[str]:
    """把库里存的逗号分隔文本拆成工具名数组。"""
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def tools_text(value: Any) -> str:
    """把工具列表规整成库里存的逗号分隔文本。"""
    if isinstance(value, str):
        items = [item.strip() for item in value.split(",")]
    elif isinstance(value, list):
        items = [str(item).strip() for item in value]
    else:
        items = []
    return ", ".join(item for item in items if item)


def runtime_dict(metadata: dict | None) -> dict[str, Any]:
    """从 metadata 读运行档；脏数据不抛，退回 fast（列表页不能因为历史脏数据 500）。"""
    try:
        runtime = parse_skill_runtime(metadata)
    except SkillRuntimeError:
        return {"profile": "fast", "image": "", "timeoutMs": None}
    return {
        "profile": runtime.profile,
        "image": runtime.image,
        "timeoutMs": runtime.timeout_ms,
    }


def resource_payload(rows: list[Any]) -> list[dict[str, Any]]:
    """资源行 → 前端形状（不带内容）。"""
    return [
        {
            "path": row.path,
            "sizeBytes": row.size_bytes,
            "mimeType": row.mime_type,
            "isText": bool(row.is_text),
        }
        for row in rows
    ]


def skill_payload(
    row: Any,
    used_by: list[str] | None = None,
    resources: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把技能行整理成前端形状。

    resources 只有详情接口才带（列表页不差量查每行的资源，避免 N+1）。
    """
    payload: dict[str, Any] = {
        "code": row.code,
        "name": row.name,
        "description": row.description or "",
        "license": row.license or "",
        "compatibility": row.compatibility or "",
        "metadata": dict(row.metadata_ or {}),
        "allowedTools": split_tools(row.allowed_tools),
        "body": row.body or "",
        "status": row.status or "published",
        "enabled": bool(row.enabled),
        "origin": row.origin or "manual",
        "version": row.version,
        "contentHash": row.content_hash or "",
        "runtime": runtime_dict(row.metadata_),
        "usedBy": list(used_by or []),
        "createdAt": row.created_at.isoformat() if row.created_at else None,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
    }
    if resources is not None:
        payload["resources"] = resources
    return payload


async def detail_payload(db: Any, row: Any) -> dict[str, Any]:
    """详情形状：带 usedBy 与资源清单。"""
    bindings = await agent_repo.skill_binding_map(db)
    rows = await skill_repo.list_resources(db, row.id)
    return skill_payload(row, bindings.get(row.code, []), resource_payload(rows))


def field_errors(exc: Exception) -> dict[str, str]:
    """把校验错误压成「字段 → 机器码（或兜底说明）」。"""
    if isinstance(exc, ValidationError):
        errors: dict[str, str] = {}
        for item in exc.errors():
            name = str((item.get("loc") or ("form",))[-1])
            kind = str(item.get("type") or "")
            # pydantic 的 type 与前端 err.* 词典同名的直接当机器码用；
            # 认不出的（pattern / 范围一类）退回 pydantic 原文，由前端原样显示。
            known = kind in {
                "missing",
                "string_too_short",
                "string_too_long",
                "too_short",
                "too_long",
                "int_parsing",
                "bool_parsing",
            }
            errors.setdefault(name, kind if known else (item.get("msg") or "invalid_value"))
        return errors
    return {"body": str(exc)}


def runtime_metadata(body: dict[str, Any], existing: dict | None) -> dict | None:
    """读表单里的运行档三项，校验后并回 metadata；一项都没传时返回 None（= 不动）。

    值本身没有逻辑可写：档位只有 fast / isolated，image 只对 isolated 有意义，
    timeout 是毫秒整数且在 skill_runtime 给的范围里——最后一步仍交给
    parse_skill_runtime 兜底，免得两处规则漂移。
    """
    if not any(key in body for key in ("runtimeProfile", "runtimeImage", "runtimeTimeoutMs")):
        return None
    profile = str(body.get("runtimeProfile") or "fast").strip().lower()
    image = str(body.get("runtimeImage") or "").strip()
    raw_timeout = str(body.get("runtimeTimeoutMs") or "").strip()
    errors: dict[str, str] = {}
    if profile not in ("fast", "isolated"):
        errors["runtimeProfile"] = "invalid_value"
    if image and profile != "isolated":
        errors["runtimeImage"] = "invalid_value"
    timeout_ms: int | None = None
    if raw_timeout:
        try:
            timeout_ms = int(raw_timeout)
        except ValueError:
            errors["runtimeTimeoutMs"] = "int_parsing"
    if errors:
        raise ApiError(
            "invalid_input", "运行档声明不合法", status_code=400, field_errors=errors
        )
    merged = {k: v for k, v in (existing or {}).items() if k not in _RUNTIME_KEYS}
    merged[KEY_PROFILE] = profile
    if image:
        merged[KEY_IMAGE] = image
    if timeout_ms is not None:
        merged[KEY_TIMEOUT] = str(timeout_ms)
    try:
        parse_skill_runtime(merged)
    except SkillRuntimeError as exc:
        raise ApiError(
            "invalid_input",
            f"运行档声明不合法：{exc}",
            status_code=400,
            field_errors={"runtimeTimeoutMs": "invalid_value"},
        ) from exc
    return merged


async def snapshot(db: Any, skill: Any, author: str, note: str) -> None:
    """把技能当前状态写一条修订快照（正文 + 资源清单 + 资源正文）。

    修订快照按 (skill_id, version) 唯一，而「版本号」在这套代码里有两种记法：
    历史 API（/api/skills）在**写入后**记这个版本的内容，这条 JSON API 在
    **改写前**记当前版本的内容——两种记法记的都是「vN 的内容」。同一版本已有
    快照时直接跳过：内容本来就一样，再写只会撞唯一约束。
    """
    if await skill_repo.get_revision(db, skill.id, skill.version) is not None:
        return
    rows = await skill_repo.list_resources(db, skill.id)
    await skill_repo.add_revision(
        db,
        skill.id,
        skill.version,
        skill.body or "",
        [
            {
                "path": row.path,
                "sha256": hashlib.sha256(row.content).hexdigest(),
                "is_text": bool(row.is_text),
                "size_bytes": row.size_bytes,
            }
            for row in rows
        ],
        author,
        note,
        resource_blobs=[
            {
                "path": row.path,
                "mime_type": row.mime_type,
                "is_text": row.is_text,
                "content": row.content,
            }
            for row in rows
        ],
    )


async def rehash(db: Any, skill: Any, body: str | None = None) -> str:
    """按当前正文 + 全部资源重算内容指纹。"""
    rows = await skill_repo.list_resources(db, skill.id)
    return compute_content_hash(
        (skill.body or "") if body is None else body,
        [(row.path, row.content) for row in rows],
    )

#: multipart 表单没有类型，布尔开关只能按文本认。
_TRUE_TEXT = frozenset({"1", "true", "yes", "on"})


def package_error(exc: SkillImportError) -> ApiError:
    """包解析失败 → 400 + 机器码；具体原因（哪条路径、多少字节）放 detail。"""
    return ApiError("invalid_skill_package", str(exc), status_code=400)


async def read_upload(form: Any, field: str = "file") -> bytes:
    """从 multipart 表单里读一个上传文件，并卡住大小上限。

    admin-web 的 /admin/api 上没有请求体上限中间件（它只装在客户端服务与
    历史 /api 上），所以上传的大小必须在这里自己卡：多读一个字节就知道超没超，
    不把超限的字节全部读进内存。
    """
    upload = form.get(field)
    if upload is None or isinstance(upload, str):
        raise ApiError(
            "invalid_input",
            "缺少上传文件",
            status_code=400,
            field_errors={field: "required"},
        )
    limit = settings.skill_upload_max_bytes
    data = await upload.read(limit + 1)
    if not data:
        raise ApiError(
            "invalid_input",
            "上传的文件是空的",
            status_code=400,
            field_errors={field: "required"},
        )
    if len(data) > limit:
        raise ApiError(
            "payload_too_large",
            f"上传的文件超过 {limit} 字节上限",
            status_code=413,
        )
    return data


def form_flag(form: Any, name: str) -> bool:
    """读 multipart 表单里的布尔开关（"1" / "true" / "on" 都算真）。"""
    return str(form.get(name) or "").strip().lower() in _TRUE_TEXT


def preview_payload(package: SkillPackage) -> dict[str, Any]:
    """技能包 → 预览形状（前端「解析并预览」面板直接渲染它）。"""
    resources = [
        {
            "path": path,
            "sizeBytes": len(content),
            "mimeType": guess_mime_type(path),
            "isText": is_text_path(path),
        }
        for path, content in package.resources
    ]
    frontmatter = package.frontmatter
    return {
        "package": {
            "code": frontmatter.name,
            "name": frontmatter.name,
            "description": frontmatter.description,
            "license": frontmatter.license,
            "compatibility": frontmatter.compatibility,
            "metadata": dict(frontmatter.metadata),
            "allowedTools": split_tools(frontmatter.allowed_tools),
            "body": package.body,
            "bodyChars": len(package.body),
            "resources": resources,
            "totalResourceBytes": sum(len(content) for _, content in package.resources),
            "sourceDir": package.source_dir,
            "runtime": runtime_dict(frontmatter.metadata),
        },
        "warnings": scan_skill_risks(package.body, package.resources),
    }
