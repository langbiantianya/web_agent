"""常用 Agent 工作流模板（V4.16）。

模板不是「示例 JSON」堆在前端：定义放在后端，保存路径与画布校验仍走
``WorkflowDefinition`` 这唯一一份图规则。管理端只拿到模板的展示元数据，
创建时提交 ``templateId`` + 初始 ``agentCode``，由后端展开成图定义。

所有模板都只使用选中 Agent 的 code（不同节点通过 V4.15 的
``agentOverrides`` 做步骤级特化），因此用户只需先建好一个 Agent，就能得到
可运行的多节点骨架；之后在画布上把某个节点的 Agent 换成专用 Agent 即可。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.workflow_def import WorkflowDefinition


@dataclass(frozen=True)
class WorkflowTemplate:
    """一个工作流模板的展示信息。"""

    id: str
    name: str
    name_en: str
    description: str
    description_en: str


TEMPLATES: tuple[WorkflowTemplate, ...] = (
    WorkflowTemplate(
        id="single",
        name="单步对话",
        name_en="Single-step chat",
        description="一个 Agent 直接回答用户问题，适合作为最小起点。",
        description_en="One agent answers the user directly; the smallest starting point.",
    ),
    WorkflowTemplate(
        id="plan_execute",
        name="计划 → 执行 → 总结",
        name_en="Plan → execute → summarize",
        description="先拆解任务，再逐步执行，最后汇总成简洁答复。",
        description_en="Break the task down, execute it, then summarize the answer.",
    ),
    WorkflowTemplate(
        id="sequential",
        name="初稿 → 优化",
        name_en="Draft → refine",
        description="同一 Agent 先写初稿，再基于上游结果做核对与润色。",
        description_en="Draft with one agent, then fact-check and polish the upstream result.",
    ),
    WorkflowTemplate(
        id="parallel_review",
        name="并行分析 → 汇总",
        name_en="Parallel analysis → synthesis",
        description="初稿后并行做事实核查与风险评审，再由汇总节点合并结论。",
        description_en="Run fact-check and risk review in parallel, then synthesize both.",
    ),
    WorkflowTemplate(
        id="approval_flow",
        name="生成 → 人工审批 → 定稿",
        name_en="Generate → human approval → finalize",
        description="初稿必须经过人工审批，批准后再生成最终版本。",
        description_en="Draft, pause for human approval, then produce the final version.",
    ),
)

_TEMPLATE_IDS = {spec.id for spec in TEMPLATES}

#: 通用的上游输入模板：所有节点都能看到用户问题与已有上游产出。
_INPUT_TEMPLATE = "用户问题：\n{{user_input}}\n\n上游结果：\n{{upstream}}"


def template_options() -> list[dict[str, str]]:
    """返回给管理端列表接口的模板元数据。"""
    return [
        {
            "id": spec.id,
            "name": spec.name,
            "nameEn": spec.name_en,
            "description": spec.description,
            "descriptionEn": spec.description_en,
        }
        for spec in TEMPLATES
    ]


def template_exists(template_id: str) -> bool:
    """模板 id 是否存在。"""
    return template_id in _TEMPLATE_IDS


def build_template_definition(template_id: str, agent_code: str) -> dict[str, Any] | None:
    """按模板 id 与初始 Agent code 生成图定义。

    Args:
        template_id: 模板 id（见 :data:`TEMPLATES`）。
        agent_code: 所有 Agent 节点的初始 ``agentCode``。

    Returns:
        可由 :class:`WorkflowDefinition` 校验的定义字典；未知模板返回 ``None``。
    """
    builders = {
        "single": _single,
        "plan_execute": _plan_execute,
        "sequential": _sequential,
        "parallel_review": _parallel_review,
        "approval_flow": _approval_flow,
    }
    builder = builders.get(template_id)
    if builder is None:
        return None
    definition = builder(agent_code)
    # 模板是代码内常量，但仍过一遍唯一一份图规则：改模板时不可能悄悄产出
    # 跑不起来的图。
    WorkflowDefinition.model_validate(definition)
    return definition


def _single(agent_code: str) -> dict[str, Any]:
    """单节点模板。"""
    return {
        "entry": "answer",
        "nodes": [
            {
                "id": "answer",
                "type": "agent",
                "label": "直接回答",
                "agentCode": agent_code,
                "outputKey": "answer",
            }
        ],
        "edges": [],
        "inputTemplate": "用户问题：\n{{user_input}}",
    }


def _plan_execute(agent_code: str) -> dict[str, Any]:
    """计划 → 执行 → 总结模板。"""
    return {
        "entry": "plan",
        "nodes": [
            {
                "id": "plan",
                "type": "agent",
                "label": "制定计划",
                "agentCode": agent_code,
                "outputKey": "plan",
                "agentOverrides": {
                    "systemPrompt": "先分析用户任务，拆解执行步骤与验收标准；只输出计划，不要直接给最终答案。"
                },
            },
            {
                "id": "execute",
                "type": "agent",
                "label": "执行计划",
                "agentCode": agent_code,
                "outputKey": "execution",
                "agentOverrides": {
                    "systemPrompt": "严格按照上游计划逐步执行，补齐必要细节；遇到缺失信息时说明假设。"
                },
            },
            {
                "id": "summary",
                "type": "agent",
                "label": "总结答复",
                "agentCode": agent_code,
                "outputKey": "final",
                "agentOverrides": {
                    "systemPrompt": "基于计划与执行结果，给用户一份简洁、可直接使用的最终答复。"
                },
            },
        ],
        "edges": [
            {"from": "plan", "to": "execute"},
            {"from": "execute", "to": "summary"},
        ],
        "inputTemplate": _INPUT_TEMPLATE,
    }


def _sequential(agent_code: str) -> dict[str, Any]:
    """初稿 → 优化模板。"""
    return {
        "entry": "draft",
        "nodes": [
            {
                "id": "draft",
                "type": "agent",
                "label": "初稿",
                "agentCode": agent_code,
                "outputKey": "draft",
            },
            {
                "id": "refine",
                "type": "agent",
                "label": "优化定稿",
                "agentCode": agent_code,
                "outputKey": "final",
                "agentOverrides": {
                    "systemPrompt": "基于上游初稿做事实核对、结构重排和表达优化；保留关键信息，输出可直接交付的最终版本。"
                },
            },
        ],
        "edges": [{"from": "draft", "to": "refine"}],
        "inputTemplate": _INPUT_TEMPLATE,
    }


def _parallel_review(agent_code: str) -> dict[str, Any]:
    """并行事实核查 + 风险评审 → 汇总模板。"""
    return {
        "entry": "draft",
        "nodes": [
            {
                "id": "draft",
                "type": "agent",
                "label": "初稿",
                "agentCode": agent_code,
                "outputKey": "draft",
            },
            {
                "id": "facts",
                "type": "agent",
                "label": "事实核查",
                "agentCode": agent_code,
                "outputKey": "facts",
                "agentOverrides": {
                    "systemPrompt": "你是事实核查员。逐条检查上游初稿中的事实、数据与引用；指出错误、存疑与需要补充证据的地方。"
                },
            },
            {
                "id": "risks",
                "type": "agent",
                "label": "风险评审",
                "agentCode": agent_code,
                "outputKey": "risks",
                "agentOverrides": {
                    "systemPrompt": "你是风险评审员。从遗漏、反例、边界条件与潜在误导角度评审上游初稿，列出具体风险。"
                },
            },
            {
                "id": "synthesis",
                "type": "agent",
                "label": "综合定稿",
                "agentCode": agent_code,
                "outputKey": "final",
                "agentOverrides": {
                    "systemPrompt": "综合初稿、事实核查与风险评审，解决冲突并给出最终版本；不要简单拼接评审意见。"
                },
            },
        ],
        "edges": [
            {"from": "draft", "to": "facts"},
            {"from": "draft", "to": "risks"},
            {"from": "facts", "to": "synthesis"},
            {"from": "risks", "to": "synthesis"},
        ],
        "inputTemplate": _INPUT_TEMPLATE,
    }


def _approval_flow(agent_code: str) -> dict[str, Any]:
    """生成 → 人工审批 → 定稿模板。"""
    return {
        "entry": "draft",
        "nodes": [
            {
                "id": "draft",
                "type": "agent",
                "label": "生成初稿",
                "agentCode": agent_code,
                "outputKey": "draft",
            },
            {
                "id": "review",
                "type": "approval",
                "label": "人工审批",
                "prompt": "请审阅上游初稿；批准后进入最终定稿，驳回则终止本次流程。",
                "outputKey": "review",
                "requiredApprovals": 1,
                "approvalTimeoutAction": "reject",
            },
            {
                "id": "finalize",
                "type": "agent",
                "label": "最终定稿",
                "agentCode": agent_code,
                "outputKey": "final",
                "agentOverrides": {
                    "systemPrompt": "根据上游初稿与审批意见输出最终版本；若审批意见要求修改，必须逐条落实。"
                },
            },
        ],
        "edges": [
            {"from": "draft", "to": "review"},
            {"from": "review", "to": "finalize"},
        ],
        "inputTemplate": _INPUT_TEMPLATE,
    }


__all__ = [
    "TEMPLATES",
    "WorkflowTemplate",
    "build_template_definition",
    "template_exists",
    "template_options",
]
