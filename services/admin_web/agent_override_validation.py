"""工作流节点级 Agent 覆盖的跨表校验（V4.15）。

图形状由 :mod:`app.core.workflow_def` 的 pydantic 校验；这里补上「覆盖里的
``tools`` / ``skills`` 是否真实存在且启用」这类需要查库的判断。保存期就拒绝，
避免运行到某个节点才发现工具名拼错、模型只能反复调用失败。
"""

from __future__ import annotations

from typing import Any

from app.core.skill_names import SkillConfigError, normalize_skill_codes
from app.core.tools import ToolConfigError, normalize_tool_names
from app.repo.mcp_repo import mcp_tool_repo
from app.repo.skill_repo import skill_repo
from app.repo.tool_setting_repo import tool_setting_repo


async def override_errors(
    db: Any,
    definition: dict,
    tenant_id: str,
    *,
    locale: str = "zh-CN",
) -> list[dict[str, Any]]:
    """校验所有节点上 ``agentOverrides`` 的工具与技能引用。"""
    overrides: list[tuple[str, dict]] = []
    for node in definition.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        raw = node.get("agentOverrides")
        if isinstance(raw, dict):
            overrides.append((str(node.get("id") or ""), raw))
    if not overrides:
        return []

    mcp_names: set[str] | None = None
    disabled_tools: set[str] | None = None
    skill_codes: set[str] | None = None
    errors: list[dict[str, Any]] = []
    english = locale == "en"

    for node_id, raw in overrides:
        if isinstance(raw.get("tools"), list):
            if mcp_names is None:
                mcp_names = await mcp_tool_repo.qualified_names(
                    db, tenant_id=tenant_id, only_enabled=True
                )
            if disabled_tools is None:
                disabled_tools = await tool_setting_repo.disabled_names(db)
            try:
                normalize_tool_names(
                    raw.get("tools"), mcp_names, disabled=disabled_tools
                )
            except ToolConfigError as exc:
                errors.append(
                    _error(
                        node_id,
                        "agentOverrides.tools",
                        f"Agent override tools are invalid: {exc}"
                        if english
                        else f"节点级覆盖的工具配置不合法：{exc}",
                    )
                )
        if isinstance(raw.get("skills"), list):
            if skill_codes is None:
                skill_codes = {
                    row.code
                    for row in await skill_repo.list(
                        db,
                        only_enabled=True,
                        limit=1000,
                        tenant_id=tenant_id,
                    )
                }
            try:
                normalize_skill_codes(raw.get("skills"), skill_codes)
            except SkillConfigError as exc:
                errors.append(
                    _error(
                        node_id,
                        "agentOverrides.skills",
                        f"Agent override skills are invalid: {exc}"
                        if english
                        else f"节点级覆盖的技能配置不合法：{exc}",
                    )
                )
    return errors


def _error(node_id: str, field: str, message: str) -> dict[str, Any]:
    """构造带节点与字段定位的校验错误。"""
    entry: dict[str, Any] = {
        "message": message,
        "code": "invalid_agent_override",
        "field": field,
    }
    if node_id:
        entry["node"] = node_id
        entry["nodes"] = [node_id]
    return entry


__all__ = ["override_errors"]
