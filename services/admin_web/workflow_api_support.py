"""工作流 JSON API 的取值适配与响应形状辅助。

从 ``routes/api_workflows.py`` 抽出：这两个函数/类与路由无关，放在这里
既能保住「单文件不超过 350 行」的结构约束，也让其它模块（例如未来的
导出/导入接口）可以直接复用同一份前端形状。
"""

from __future__ import annotations

import json
from typing import Any

from services.admin_web.api_support import ApiError


class JsonForm:
    """把 JSON 对象包装成表单那样的取值接口。

    ``prepare_workflow_create`` / ``prepare_workflow_update`` 收的是
    「表单」——一个能按名字取值的对象。造这么一个小适配器，就能让
    API 与管理面共用同一份创建/更新逻辑，而不是把校验规则再写一遍。
    """

    #: JSON 字段名到表单字段名的对照。
    #:
    #: 管理面 API 统一用 camelCase，内部表单字段是 snake_case。少了这层翻译，
    #: ``agentCode`` 会被当成未知字段丢掉，初始 Agent 校验于是永远失败。
    _ALIASES = {"agent_code": "agentCode", "template_id": "templateId"}

    def __init__(self, data: dict[str, Any]) -> None:
        """记住原始 JSON 对象，后续按表单名取值。"""
        self._data = data

    def get(self, name: str, default: Any = "") -> Any:
        """按名字取值；表单字段名找不到就按别名找 camelCase 的 JSON 键。"""
        if name in self._data:
            value = self._data[name]
            if name == "definition" and isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False)
            return value
        alias = self._ALIASES.get(name)
        if alias is not None and alias in self._data:
            return self._data[alias]
        return default


def workflow_update_errors(
    body: dict[str, Any], *, locale: str = "zh-CN"
) -> list[dict[str, str]]:
    """校验 ``PUT /admin/api/workflows/{code}`` 的元信息字段。

    只在字段**出现**时校验：未提交的字段沿用库里现值（只带 ``definition``
    的调用方不该把名称清空，也不该顺手把工作流停用）。名称必须非空且不
    超长、描述不超长、``enabled`` 必须是布尔值——与创建路径的
    ``WorkflowCreate`` 约束保持一致，否则一个 PUT 就能把名字改成空串。
    """
    errors: list[dict[str, str]] = []
    if "name" in body:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append(
                {
                    "field": "name",
                    "message": (
                        "Workflow name is required"
                        if locale == "en"
                        else "工作流名称不能为空"
                    ),
                }
            )
        elif len(name) > 128:
            errors.append(
                {
                    "field": "name",
                    "message": (
                        "Workflow name is too long"
                        if locale == "en"
                        else "工作流名称过长"
                    ),
                }
            )
    if "description" in body:
        description = body.get("description")
        if not isinstance(description, str) or len(description) > 512:
            errors.append(
                {
                    "field": "description",
                    "message": (
                        "Workflow description is invalid or too long"
                        if locale == "en"
                        else "工作流描述不合法或过长"
                    ),
                }
            )
    if "enabled" in body and not isinstance(body.get("enabled"), bool):
        errors.append(
            {
                "field": "enabled",
                "message": (
                    "enabled must be a boolean"
                    if locale == "en"
                    else "enabled 必须是布尔值"
                ),
            }
        )
    return errors


def workflow_payload(row: Any, *, include_definition: bool = False) -> dict[str, Any]:
    """把工作流行整理成前端形状。"""
    payload: dict[str, Any] = {
        "code": row.code,
        "name": row.name,
        "description": row.description or "",
        "enabled": bool(row.enabled),
        "version": row.version,
        "nodeCount": len((row.definition or {}).get("nodes") or []),
        "createdAt": row.created_at.isoformat() if row.created_at else None,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
    }
    if include_definition:
        payload["definition"] = row.definition or {}
    return payload


async def ensure_workflow_not_orchestration(
    db: Any, code: str, *, disabling: bool
) -> None:
    """工作流被智能体绑成「编排」时不能删、也不能停用（V4.14）。

    现代智能体是「指令 + 能力 + 编排」的组合，``agent.workflow_code`` 指的
    就是它的默认编排。删掉或停用它，那个智能体的入口立刻 409——与其等用户
    撞上，不如在管理面直接拦下来并说清是谁在用它。

    Args:
        db: 请求级 AsyncSession。
        code: 工作流 code。
        disabling: True 表示这次动作是「停用」，否则是「删除」（只影响文案）。

    Raises:
        ApiError: 存在绑定的智能体（409 ``workflow_in_use``）。
    """
    from app.repo.agent_repo import agent_repo
    from services.admin_web.api_support import ApiError

    bound = await agent_repo.agents_binding_workflow(db, code)
    if not bound:
        return
    verb = "停用" if disabling else "删除"
    raise ApiError(
        "workflow_in_use",
        f"该工作流正被智能体绑定为编排（{'、'.join(bound)}），不能{verb}",
        status_code=409,
    )

def workflow_create_error(error: str) -> ApiError:
    """把 ``prepare_workflow_create`` 的错误码翻成带字段定位的 400。"""
    if error == "invalid_template":
        return ApiError(
            "invalid_input",
            "工作流模板不存在",
            status_code=400,
            field_errors={"templateId": "template_not_found"},
        )
    if error == "invalid_definition":
        # 直接提交 definition JSON 的路径（不走初始 Agent / 模板）失败，
        # 报错要落在 definition 上；沿用「初始 Agent 不存在」会把人带偏。
        return ApiError(
            "invalid_input",
            "工作流定义不合法",
            status_code=400,
            field_errors={"definition": "invalid_definition"},
        )
    return ApiError(
        "invalid_input",
        "初始 Agent 不存在或已停用",
        status_code=400,
        field_errors={"agentCode": "agent_not_enabled"},
    )
