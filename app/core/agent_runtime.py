"""Agent 运行时配置的组合与生效规则（V4.15）。

现代智能体不是单条提示词，而是「指令 + 模型参数 + 工具/技能 + 预算 + 编排」的
组合。本模块只放两类**跨入口共用**的规则：

- Agent 字段如何决定实际生效的工具与轮次预算（``AgentRunner`` 与提示词预览
  必须用同一份口径）；
- 工作流节点上的 ``agentOverrides`` 如何合并到基础 Agent（只复制、不改库里的
  共享 ORM 实例，避免一次 run 里多个节点互相串配置）。

技能模式的默认值刻意是 ``eager``（整篇注入），与历史版本行为一致；管理端新建
Agent 的表单显式选择 ``progressive``（先目录、按需 ``skill_read`` 读正文）。
这样升级不会悄悄改变存量 Agent 的提示词。
"""

from __future__ import annotations

import copy
from typing import Any

from app.config.settings import settings
from app.core.skill_context import current_skill_codes
from app.core.tool_policy import enabled_tool_names, policy_for
from app.core.tools import known_tool_names

SKILL_MODE_EAGER = "eager"
SKILL_MODE_PROGRESSIVE = "progressive"
SKILL_MODES = (SKILL_MODE_EAGER, SKILL_MODE_PROGRESSIVE)


def normalize_skill_mode(value: Any) -> str:
    """把任意值归一成合法的技能注入模式（读路径宽容）。"""
    text = str(value or "").strip().lower()
    return SKILL_MODE_PROGRESSIVE if text == SKILL_MODE_PROGRESSIVE else SKILL_MODE_EAGER


def agent_skill_mode(agent: Any) -> str:
    """返回某个 Agent 实际生效的技能模式。"""
    return normalize_skill_mode(getattr(agent, "skill_mode", None))


def effective_tool_names(agent: Any) -> list[str] | None:
    """返回实际展开给模型的工具名列表。

    在原有「``tools`` 白名单 × ``tool_policy``」之上补一条：``progressive`` 技能
    模式需要模型能调用 ``skill_read`` 才能按需读到技能正文。这个工具**只对当前
    上下文里已授权技能生效**，所以可以安全地自动加入，不需要管理员在 Agent 的
    ``tools`` 列表里手工再勾一次。

    若管理员在 ``tool_policy`` 里显式禁用了 ``skill_read``，这里尊重该策略，不会
    绕过显式禁用。
    """
    policy = getattr(agent, "tool_policy", None)
    names = enabled_tool_names(
        known_tool_names(getattr(agent, "tools", None)), policy
    )
    if agent_skill_mode(agent) != SKILL_MODE_PROGRESSIVE:
        return names
    if not current_skill_codes():
        return names
    if not policy_for(policy, "skill_read").enabled:
        return names
    merged = list(names or [])
    if "skill_read" not in merged:
        merged.append("skill_read")
    return merged


def agent_max_tool_rounds(agent: Any) -> int:
    """该 Agent 的模型调用轮次上限；未配置时用全局默认值。"""
    value = getattr(agent, "max_tool_rounds", None)
    try:
        configured = int(value) if value is not None else 0
    except (TypeError, ValueError):
        configured = 0
    return configured if configured >= 1 else max(1, settings.tool_max_rounds)


def apply_agent_overrides(agent: Any, overrides: Any) -> Any:
    """把工作流节点级 ``agentOverrides`` 合并到一个 Agent 的浅拷贝上。

    合并语义（每条都按「未填 = 继承」处理）：

    - ``systemPrompt``：默认 ``append``，追加在基础提示词之后；``systemPromptMode
      = "replace"`` 时整段替换；
    - ``model`` / ``temperature`` / ``maxTokens`` / ``maxToolRounds``：非空时替换；
    - ``tools`` / ``skills``：``None`` 继承；显式空数组表示「这一步一个都不用」；
    - ``skillMode`` / ``responseFormat`` / ``responseSchema``：非空时替换。

    Args:
        agent: 工作流节点引用的基础 Agent（ORM 实例或测试替身）。
        overrides: ``WorkflowNode.agentOverrides``；为空则原样返回。

    Returns:
        合并后的 Agent 拷贝；绝不修改传入对象。
    """
    if overrides is None:
        return agent
    merged = copy.copy(agent)

    prompt = str(getattr(overrides, "systemPrompt", "") or "")
    if prompt:
        mode = str(getattr(overrides, "systemPromptMode", "append") or "append")
        if mode == "replace":
            merged.system_prompt = prompt
        else:
            base = str(getattr(agent, "system_prompt", "") or "")
            merged.system_prompt = f"{base}\n\n{prompt}" if base else prompt

    model = str(getattr(overrides, "model", "") or "").strip()
    if model:
        merged.model = model

    temperature = getattr(overrides, "temperature", None)
    if temperature is not None:
        merged.temperature = temperature

    max_tokens = getattr(overrides, "maxTokens", None)
    if max_tokens is not None:
        merged.max_tokens = max_tokens

    tools = getattr(overrides, "tools", None)
    if tools is not None:
        merged.tools = list(tools)

    skills = getattr(overrides, "skills", None)
    if skills is not None:
        merged.skills = list(skills)

    skill_mode = getattr(overrides, "skillMode", None)
    if skill_mode is not None:
        merged.skill_mode = skill_mode

    max_rounds = getattr(overrides, "maxToolRounds", None)
    if max_rounds is not None:
        merged.max_tool_rounds = max_rounds

    response_format = getattr(overrides, "responseFormat", None)
    if response_format is not None:
        merged.response_format = response_format

    response_schema = getattr(overrides, "responseSchema", None)
    if response_schema is not None:
        merged.response_schema = response_schema

    return merged


__all__ = [
    "SKILL_MODE_EAGER",
    "SKILL_MODE_PROGRESSIVE",
    "SKILL_MODES",
    "agent_max_tool_rounds",
    "agent_skill_mode",
    "apply_agent_overrides",
    "effective_tool_names",
    "normalize_skill_mode",
]
