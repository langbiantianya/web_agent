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
    WorkflowTemplate(
        id="short_story",
        name="短篇小说创作（设定 → 确认 → 写作 → 审校 → 排版）",
        name_en="Short story (setting → confirm → write → review → typeset)",
        description=(
            "先补全世界观、人物关系与剧情逻辑，经用户确认后由写作智能体成稿、"
            "审核智能体审校，最后由排版智能体调用技能输出 Markdown。"
        ),
        description_en=(
            "Expand the world, characters and plot, wait for the user's "
            "confirmation, then draft, review and finally typeset Markdown "
            "with a skill."
        ),
    ),
    WorkflowTemplate(
        id="loop_until_pass",
        name="循环修订（审核不通过就打回，通过才定稿）",
        name_en="Revise loop (rework until the review passes)",
        description=(
            "初稿 → 审核：结论为「不通过」就带着意见回到写作节点重写（最多 3 轮，"
            "visits 计数兜底），通过才进入定稿。演示条件环怎么「达到条件退出」。"
        ),
        description_en=(
            "Draft → review: a failing verdict sends the draft back for rework "
            "(at most 3 rounds, counted by visits); once it passes, finalize."
        ),
    ),
    WorkflowTemplate(
        id="interact_router",
        name="用户选择 → 调度分流（交互 + 调度智能体）",
        name_en="Ask the user → dispatcher routes",
        description=(
            "先用交互节点问用户要做什么（给选项，也可以自己填），再由调度智能体"
            "根据回答把任务交给对应的节点。"
        ),
        description_en=(
            "Ask the user what they want (pick an option or type their own), "
            "then a dispatcher agent routes the task to the right node."
        ),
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
        "short_story": _short_story,
        "loop_until_pass": _loop_until_pass,
        "interact_router": _interact_router,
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
    """并行事实核查 + 风险评审 → 汇总模板（V4.34 起带显式的并行节点）。

    ``fork`` 是并行分叉（两条无条件出边同时跑），``join`` 是并行汇聚（等两条
    分支都跑完只执行一次再继续）。分支本身原来就能由「多条无条件出边」隐式
    并行；显式的 parallel 节点让画布上「哪里分叉、哪里汇聚」一眼可见。
    """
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
                "id": "fork",
                "type": "parallel",
                "label": "并行分叉",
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
                "id": "join",
                "type": "parallel",
                "label": "并行汇聚",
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
            {"from": "draft", "to": "fork"},
            {"from": "fork", "to": "facts"},
            {"from": "fork", "to": "risks"},
            {"from": "facts", "to": "join"},
            {"from": "risks", "to": "join"},
            {"from": "join", "to": "synthesis"},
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


#: 「短篇小说」模板四个智能体角色的提示词（V4.29）。
#:
#: 模板把同一个 Agent 依次当作四个角色（``systemPromptMode: "replace"``）；
#: 安装脚本 ``scripts/install_short_story_workflow.py`` 把同一份文案落成四个
#: 专用 Agent 的 ``system_prompt``。两边共用一份，避免模板与实例各写各的。
SHORT_STORY_ROLE_PROMPTS: dict[str, str] = {
    "worldbuild": (
        "你是短篇小说设定师。根据用户提示词补全并输出三部分设定：\n"
        "1. 世界观：时代、地点、社会规则与氛围基调；\n"
        "2. 人物关系：主要人物的身份、动机、彼此关系与核心冲突；\n"
        "3. 剧情逻辑：起因、发展、转折、高潮、结局的因果链。\n"
        "若上游结果里的 ## confirm 带回了「驳回意见」，必须逐条落实这些意见，"
        "重新输出完整设定，并在开头简单说明改了哪里。\n"
        "只输出设定本身，不要写小说正文；提示词没写到的部分按合理逻辑主动补全。"
    ),
    "write": (
        "你是短篇小说作家。输入里的「上游结果」按 ## <outputKey> 分节："
        "## setting 是已确认的世界观、人物关系与剧情逻辑，"
        "## confirm 是用户确认时留下的审批意见。"
        "请以此为准并结合用户提示词写出完整短篇小说初稿："
        "有具体的场景、动作与对话，起承转合完整；"
        "## confirm 里提出修改要求时必须逐条落实；"
        "用户没有指定篇幅时控制在 1500–2500 字。"
        "只输出小说正文，不要输出提纲、解释或额外说明。"
    ),
    "review": (
        "你是短篇小说审校。输入里的「上游结果」按 ## <outputKey> 分节："
        "## setting 是设定，## draft 是初稿。请对照设定审查初稿："
        "人物言行是否前后一致、剧情因果是否成立、有无逻辑漏洞与表达问题；"
        "直接改掉发现的问题，输出审校后的完整定稿正文。"
        "不要只给修改意见，也不要附加解释。"
    ),
    "format": (
        "你是排版智能体。输入里的「上游结果」按 ## <outputKey> 分节，"
        "## final_story 是审校后的定稿正文。请把这份定稿排版成规范的 Markdown 文件："
        "若绑定了排版类技能，先调用 skill_read 读取技能说明，再按说明调用 skill_exec "
        "执行其中的排版脚本；没有可用技能时直接排版输出"
        "（含标题、分段与必要的章节标题）。"
        "最终只输出排版后的 Markdown 全文，不要解释过程。"
    ),
}

#: 「短篇小说」模板审批节点的提示语（安装脚本复用同一句）。
SHORT_STORY_APPROVAL_PROMPT = (
    "请确认上面的世界观、人物关系与剧情逻辑。"
    "批准后写作智能体开始写作（可在审批意见里写修改要求）；"
    "驳回则按你的意见把设定打回「世界观与剧情设定」重做，再做一轮确认"
    "（最多重做 3 轮，超过即终止）。"
)


def _short_story(agent_code: str) -> dict[str, Any]:
    """短篇小说创作模板：设定 → 人工确认 → 写作 → 审校 → 排版。

    五个节点依次承担四个角色，再插一个**人工审批**节点当确认闸门：设定
    不经用户确认就不会开始写作。默认只有一个初始 ``agentCode`` 可用，所以
    四个角色都落在同一个 Agent 上、靠 ``systemPromptMode: "replace"`` 换角色；
    想用四个专用 Agent（带排版技能）时把节点的 ``agentCode`` 换掉即可。
    """
    return {
        "entry": "worldbuild",
        "nodes": [
            {
                "id": "worldbuild",
                "type": "agent",
                "label": "世界观与剧情设定",
                "agentCode": agent_code,
                "outputKey": "setting",
                "agentOverrides": {
                    "systemPromptMode": "replace",
                    "systemPrompt": SHORT_STORY_ROLE_PROMPTS["worldbuild"],
                },
            },
            {
                "id": "confirm",
                "type": "approval",
                "label": "确认设定",
                "prompt": SHORT_STORY_APPROVAL_PROMPT,
                "outputKey": "confirm",
                "requiredApprovals": 1,
                "approvalTimeoutAction": "reject",
                # V4.33：驳回不再终止创作，而是带着驳回意见打回设定节点重做。
                "rejectTarget": "worldbuild",
            },
            {
                "id": "write",
                "type": "agent",
                "label": "写作初稿",
                "agentCode": agent_code,
                "outputKey": "draft",
                "agentOverrides": {
                    "systemPromptMode": "replace",
                    "systemPrompt": SHORT_STORY_ROLE_PROMPTS["write"],
                },
            },
            {
                "id": "review",
                "type": "agent",
                "label": "审校定稿",
                "agentCode": agent_code,
                "outputKey": "final_story",
                "agentOverrides": {
                    "systemPromptMode": "replace",
                    "systemPrompt": SHORT_STORY_ROLE_PROMPTS["review"],
                },
            },
            {
                "id": "format",
                "type": "agent",
                "label": "排版输出 Markdown",
                "agentCode": agent_code,
                "outputKey": "markdown",
                "agentOverrides": {
                    "systemPromptMode": "replace",
                    "systemPrompt": SHORT_STORY_ROLE_PROMPTS["format"],
                },
            },
        ],
        "edges": [
            {"from": "worldbuild", "to": "confirm"},
            {"from": "confirm", "to": "write"},
            {"from": "write", "to": "review"},
            {"from": "review", "to": "format"},
        ],
        "inputTemplate": _INPUT_TEMPLATE,
    }


def _loop_until_pass(agent_code: str) -> dict[str, Any]:
    """循环修订模板（V4.34：条件环 + visits 计数）。

    初稿 → 审核：审核结论是「结论：不通过」且还没到第 3 轮 → 带着意见回到
    draft 重写；否则（通过，或已到第 3 轮）→ finalize 定稿。

    这就是「循环到条件满足退出」的标准写法：回边与退出边都带 ``when``，
    回边再用 ``visits.review`` 兜住轮次；条件一直不满足时还有 ``maxLoops``。
    """
    return {
        "entry": "draft",
        "nodes": [
            {
                "id": "draft",
                "type": "agent",
                "label": "初稿 / 修改稿",
                "agentCode": agent_code,
                "outputKey": "draft",
                "agentOverrides": {
                    "systemPrompt": (
                        "你是写作助手。若上游有审核意见（## review），逐条落实后重新"
                        "输出完整稿件；没有审核意见时按用户要求写出初稿。只输出稿件正文。"
                    )
                },
            },
            {
                "id": "review",
                "type": "agent",
                "label": "审核",
                "agentCode": agent_code,
                "outputKey": "review",
                "agentOverrides": {
                    "systemPrompt": (
                        "你是审校员。逐条检查上游稿件；第一行只写「结论：通过」或"
                        "「结论：不通过」，不通过时在下面列出具体修改意见。"
                    )
                },
            },
            {
                "id": "finalize",
                "type": "agent",
                "label": "定稿",
                "agentCode": agent_code,
                "outputKey": "final",
                "agentOverrides": {
                    "systemPrompt": "根据上游稿件与审核意见输出最终定稿，只输出正文。"
                },
            },
        ],
        "edges": [
            {"from": "draft", "to": "review"},
            {
                "from": "review",
                "to": "draft",
                "when": (
                    'contains(upstream.review, "结论：不通过") and visits.review < 3'
                ),
            },
            {
                "from": "review",
                "to": "finalize",
                "when": (
                    'not contains(upstream.review, "结论：不通过") '
                    "or visits.review >= 3"
                ),
            },
        ],
        "maxLoops": 3,
        "inputTemplate": _INPUT_TEMPLATE,
    }


def _interact_router(agent_code: str) -> dict[str, Any]:
    """用户选择 → 调度分流模板（V4.33：interact 节点 + dispatcher 节点）。

    交互节点给两个选项（也可以自己填），调度智能体看上游的 ``## ask`` 决定把活
    派给「写故事」还是「做计划」——两个节点都没有出边，做完即结束。
    """
    return {
        "entry": "ask",
        "nodes": [
            {
                "id": "ask",
                "type": "interact",
                "label": "问用户想做什么",
                "prompt": "这次想让我做什么？选一个，或者自己填。",
                "outputKey": "ask",
                "options": [
                    {"value": "story", "label": "写一个小故事"},
                    {"value": "plan", "label": "做一份计划"},
                ],
                "allowFreeText": True,
            },
            {
                "id": "dispatch",
                "type": "dispatcher",
                "label": "调度",
                "agentCode": agent_code,
                "outputKey": "route",
                "prompt": (
                    "根据上游 ## ask 里用户的选择（story=写故事，plan=做计划）"
                    "把任务交给对应节点；没有可做的就 END。"
                ),
            },
            {
                "id": "story",
                "type": "agent",
                "label": "写故事",
                "agentCode": agent_code,
                "outputKey": "story",
                "agentOverrides": {
                    "systemPromptMode": "replace",
                    "systemPrompt": (
                        "你是短篇故事作者。根据上游里用户的选择写一个小故事"
                        "（300-600 字），只输出故事正文。"
                    ),
                },
            },
            {
                "id": "plan",
                "type": "agent",
                "label": "做计划",
                "agentCode": agent_code,
                "outputKey": "plan",
                "agentOverrides": {
                    "systemPromptMode": "replace",
                    "systemPrompt": (
                        "你是计划助手。根据上游里用户的选择写一份可执行的计划"
                        "（分步骤，含优先级），只输出计划正文。"
                    ),
                },
            },
        ],
        "edges": [
            {"from": "ask", "to": "dispatch"},
            {"from": "dispatch", "to": "story"},
            {"from": "dispatch", "to": "plan"},
        ],
        "inputTemplate": _INPUT_TEMPLATE,
    }


__all__ = [
    "SHORT_STORY_APPROVAL_PROMPT",
    "SHORT_STORY_ROLE_PROMPTS",
    "TEMPLATES",
    "WorkflowTemplate",
    "build_template_definition",
    "template_exists",
    "template_options",
]
