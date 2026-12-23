"""JSON 字段的深度与规模守卫（跨 core / schemas 共用）。

pydantic 序列化 3000 层嵌套的 dict 会抛 "Circular reference detected (depth
exceeded)"，那是**未捕获**异常 → 500，而不是「参数不合法」应有的 400。这个
检查器同时被请求 schema（Agent 配置）和工作流节点覆盖 schema 使用，保证两边
的 JSON 限制是同一份。
"""

from __future__ import annotations

from typing import Any

MAX_JSON_DEPTH = 8
MAX_JSON_ITEMS = 500


def check_json_shape(
    value: Any, *, max_depth: int = MAX_JSON_DEPTH, max_items: int = MAX_JSON_ITEMS
) -> Any:
    """校验 JSON 字段的嵌套深度与元素总数，不合格抛 ``ValueError``。

    抛 ``ValueError`` 而不是自定义异常：pydantic 会把它包成
    ``ValidationError``，由统一异常处理器转成 400。

    Args:
        value: 待校验的 JSON 值。
        max_depth: 允许的最大嵌套层数。
        max_items: 允许的最大元素总数（dict 键数 + list 长度累加）。

    Returns:
        原样返回 ``value``，方便直接用在 validator 返回值上。

    Raises:
        ValueError: 嵌套太深或元素太多。
    """
    if value is None:
        return value
    items = 0

    def _walk(node: Any, depth: int) -> None:
        """递归遍历节点并累计元素数，超过深度或总数限制立即报错。"""
        nonlocal items
        if depth > max_depth:
            raise ValueError(f"JSON 嵌套超过 {max_depth} 层")
        if isinstance(node, dict):
            items += len(node)
            for v in node.values():
                _walk(v, depth + 1)
        elif isinstance(node, (list, tuple)):
            items += len(node)
            for v in node:
                _walk(v, depth + 1)

    _walk(value, 1)
    if items > max_items:
        raise ValueError(f"JSON 元素总数超过 {max_items} 个")
    return value
