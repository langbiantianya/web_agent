"""技能正文进提示词的拼装与预算（设计文档 §22.6 / V4.15）。

## 两种注入形态

- ``eager``（历史默认）：把绑定技能的正文整段作为独立 system 消息注入。适合
  技能很少、正文很短的场景，行为与 V4 完全一致；
- ``progressive``（Agent Skills 的渐进披露）：只注入一份技能目录
  （code + 名称 + 描述），模型需要时再调用内置工具 ``skill_read`` 读取正文。
  这样上下文预算不再被十几篇 SKILL.md 吃光，也避免把当前任务用不到的指令
  塞给模型。

## 两条硬规则

1. **独立成条**：技能正文/目录作为**独立的** system 消息，不拼进 Agent 的
   ``system_prompt`` 字段。拼进去的话，后台页面上「提示词」那一栏显示的内容就
   和实际发给模型的不一致——运营改提示词时看到的不是模型真正收到的东西。
2. **宁少勿半**：超预算时**整个技能条目不注入**，不做半个条目的截断。半个
   SKILL.md 或半个目录项都可能让模型误判，比不给更糟。
"""

from __future__ import annotations

import html
from contextvars import ContextVar, Token
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SkillPrompt:
    """一条待注入的技能。"""

    code: str
    name: str
    version: int
    body: str
    description: str = ""


@dataclass(frozen=True)
class SkillPromptPlan:
    """注入结果。"""

    # 要追加在 Agent 自己的 system_prompt 之后的 system 消息。
    messages: list[dict]
    # 被跳过的技能与原因：(code, reason)。
    skipped: list[tuple[str, str]]
    # **实际注入（整篇正文或目录项）**的技能 code。工具侧的技能白名单要用它——
    # 被预算挡掉的技能，模型压根没收到它的任何信息，自然也不该读到它的资源。
    codes: list[str] = field(default_factory=list)


def build_skill_messages(
    skills: list[SkillPrompt],
    budget: int,
    max_count: int,
    *,
    mode: str = "eager",
) -> SkillPromptPlan:
    """按声明顺序把技能拼成 system 消息。

    Args:
        skills: 待注入的技能，顺序即优先级（运营靠顺序表达优先级）。
        budget: 注入内容总字符预算。
        max_count: 最多注入几个技能。
        mode: ``eager`` 注入正文；``progressive`` 只注入可发现目录。

    Returns:
        :class:`SkillPromptPlan`。``skipped`` 里说明每个被跳过的技能为什么被跳过。
    """
    if mode != "progressive":
        return _build_eager(skills, budget, max_count)
    return _build_progressive(skills, budget, max_count)


def _build_eager(
    skills: list[SkillPrompt], budget: int, max_count: int
) -> SkillPromptPlan:
    """历史行为：整篇正文逐条注入。"""
    messages: list[dict] = []
    skipped: list[tuple[str, str]] = []
    codes: list[str] = []
    used = 0
    for index, skill in enumerate(skills):
        if index >= max_count:
            skipped.append((skill.code, f"超过注入技能数上限（{max_count}）"))
            continue
        cost = len(skill.body)
        if used + cost > budget:
            skipped.append((skill.code, f"超过提示词预算（{budget} 字符）"))
            continue
        used += cost
        messages.append({"role": "system", "content": skill.body})
        codes.append(skill.code)
    return SkillPromptPlan(messages=messages, skipped=skipped, codes=codes)


def _build_progressive(
    skills: list[SkillPrompt], budget: int, max_count: int
) -> SkillPromptPlan:
    """Agent Skills 规范的渐进披露：只注入目录（name + description），正文按需读。

    目录用规范参考实现 ``skills-ref to-prompt`` 的 ``<available_skills>`` XML
    形状（``<name>`` / ``<description>``），前面只加一段中文引导。
    """
    lines = [
        "【可用技能】",
        (
            "以下技能已绑定，但正文尚未加载。需要时先调用 skill_read 工具读取完整说明"
            "（会一并列出 scripts/、references/、assets/ 资源清单），再按说明执行："
            "scripts/ 下的脚本用 skill_exec，其他资源用 skill_resource 按需读取。"
        ),
        "<available_skills>",
    ]
    skipped: list[tuple[str, str]] = []
    codes: list[str] = []
    used = 0
    # 目录头尾本身也计入预算，避免「目录 + 一条超大描述」突破上限。
    header_cost = sum(len(line) for line in lines) + len("</available_skills>")
    for index, skill in enumerate(skills):
        if index >= max_count:
            skipped.append((skill.code, f"超过注入技能数上限（{max_count}）"))
            continue
        description = " ".join((skill.description or "").split())
        entry = "\n".join(
            [
                "<skill>",
                f"<name>{html.escape(skill.code)}</name>",
                f"<description>{html.escape(description)}</description>",
                "</skill>",
            ]
        )
        entry_cost = len(entry)
        if used + header_cost + entry_cost > budget:
            skipped.append((skill.code, f"超过提示词预算（{budget} 字符）"))
            continue
        used += entry_cost
        lines.append(entry)
        codes.append(skill.code)
    messages: list[dict] = []
    if codes:
        lines.append("</available_skills>")
        messages = [{"role": "system", "content": "\n".join(lines)}]
    return SkillPromptPlan(messages=messages, skipped=skipped, codes=codes)


# ---------------------------------------------------------------- 上下文变量

# 当前执行上下文里「这个 Agent 绑了哪些技能」。内置工具没有 Agent 参数，
# 只能从这里取——用 contextvars 是因为一次 run 里可能有多个节点并发跑，
# 而普通模块级变量在并发下会互相踩。
_current_skill_codes: ContextVar[set[str] | None] = ContextVar(
    "current_skill_codes", default=None
)


def set_current_skill_codes(codes: set[str] | None) -> Token:
    """设置当前上下文的技能白名单，返回 Token 供复位。

    Args:
        codes: 允许读取的技能 code 集合；``None`` 表示不限制。

    Returns:
        复位用的 Token。
    """
    return _current_skill_codes.set(codes)


def reset_current_skill_codes(token: Token) -> None:
    """复位技能白名单。

    Args:
        token: :func:`set_current_skill_codes` 返回的 Token。
    """
    _current_skill_codes.reset(token)


def current_skill_codes() -> set[str] | None:
    """当前上下文绑定的技能 code；``None`` 表示不限制。"""
    return _current_skill_codes.get()
