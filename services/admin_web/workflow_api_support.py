"""工作流 JSON API 的取值适配与响应形状辅助。

从 ``routes/api_workflows.py`` 抽出：这两个函数/类与路由无关，放在这里
既能保住「单文件不超过 350 行」的结构约束，也让其它模块（例如未来的
导出/导入接口）可以直接复用同一份前端形状。
"""

from __future__ import annotations

import json
from typing import Any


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
    _ALIASES = {"agent_code": "agentCode"}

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
