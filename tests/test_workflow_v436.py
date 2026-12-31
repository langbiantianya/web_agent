"""V4.36：又一批常用工作流模板（辩论 / 翻译校对 / 会议纪要 / 审批打回 / 工单分拣）。

五件事各自要钉住的命题：

1. ``parallel_debate``：显式并行节点分叉成正 / 反方两路，两路都跑完才进裁判；
2. ``translate_review`` / ``meeting_minutes``：三段串行、角色各不相同的流水线；
3. ``approval_rework``：审批节点配了 ``rejectTarget``，驳回带着意见打回初稿节点
   重做（环由审批节点兜住，配置期放行）；
4. ``triage_dispatch``：调度智能体在三个下游候选里选一个，选完即结束。

模板定义本身由 ``tests/test_workflow_templates.py`` 统一校验（每个模板都是合法
图）；这里跑的是**真的 LangGraph 执行**，确认图能从头走到尾。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.core.run_graph import NodeRunner, build_run_graph
from app.core.workflow_def import WorkflowDefinition, WorkflowNode, collect_graph_issues
from app.core.workflow_templates import build_template_definition

NEW_TEMPLATES = (
    "parallel_debate",
    "translate_review",
    "meeting_minutes",
    "approval_rework",
    "triage_dispatch",
)


@dataclass
class FakeAgent:
    """``Agent`` 行的最小替身——节点只读 ``model`` / ``description``。"""

    model: str = "fake-model"
    description: str = "通用助手"


@dataclass
class FakeResult:
    """``AgentResult`` 的最小替身。"""

    text: str
    usage: dict[str, int] = field(
        default_factory=lambda: {"prompt_tokens": 10, "completion_tokens": 5}
    )
    response_format: str = "text"
    json_value: Any = None


class FakeHub:
    """记录 emit 的假 hub。"""

    def __init__(self) -> None:
        """初始化事件记录。"""
        self.events: list[tuple[str, dict]] = []

    async def emit(self, run_id: int, event_type: Any, payload: dict) -> Any:
        """记一条事件，返回带 seq 的对象。"""
        self.events.append((str(getattr(event_type, "value", event_type)), payload))
        return type("E", (), {"seq": len(self.events)})()

    def is_cancelled(self, run_id: int) -> bool:
        """这组用例不测取消。"""
        return False


class FakeOps:
    """记录节点执行轨迹的假编排器动作；调度节点按 ``nexts`` 给出 JSON 结论。"""

    def __init__(self, nexts: list[str] | None = None) -> None:
        """``nexts`` 是调度节点依次给出的 next。"""
        self.ran: list[str] = []
        self.rendered: list[str] = []
        self.nexts = list(nexts or [])

    async def set_current_node(self, run_id: int, node_id: str) -> None:
        """空操作。"""

    async def run_with_retry(
        self, run_id: int, node: WorkflowNode, agent: Any,
        context: list[dict], rendered_input: str, user_input: str = "",
    ) -> FakeResult:
        """记录跑过哪个节点；调度节点返回 ``{"next": ...}`` 的 JSON。"""
        self.ran.append(node.id)
        self.rendered.append(rendered_input)
        if node.is_dispatcher:
            nxt = self.nexts.pop(0) if self.nexts else "END"
            return FakeResult(
                text=json.dumps({"next": nxt, "reason": "测试"}, ensure_ascii=False),
                response_format="json",
                json_value={"next": nxt, "reason": "测试"},
            )
        return FakeResult(text=f"输出-{node.id}")

    async def persist_message(
        self, run_id: int, conversation_id: int, agent_code: str, text: str
    ) -> None:
        """本组用例不看落库消息。"""

    async def finish_approval_step(
        self, run_id: int, node_id: str, approved: bool, comment: str
    ) -> None:
        """本组用例不在图里真的走审批（审批运行期由 test_workflow_v433 覆盖）。"""

    async def finish_interact_step(
        self, run_id: int, node_id: str, value: str, label: str, answered_by: str
    ) -> None:
        """本组用例不涉及交互。"""


def _definition(template_id: str) -> WorkflowDefinition:
    """按模板 id 生成定义（所有 Agent 节点都绑 demo 这一个 Agent）。"""
    payload = build_template_definition(template_id, "demo")
    assert payload is not None
    return WorkflowDefinition.model_validate(payload)


def _runner(definition: WorkflowDefinition, ops: FakeOps, hub: FakeHub) -> NodeRunner:
    """按定义装配 NodeRunner（每个 agentCode 一个假 Agent）。"""
    agents = {n.agentCode: FakeAgent() for n in definition.nodes if n.needs_agent}
    return NodeRunner(
        run_id=1,
        conversation_id=1,
        definition=definition,
        agents=agents,
        user_input="开始",
        hub=hub,
        ops=ops,
    )


def _initial() -> dict:
    """图初始状态（与编排器 ainvoke 时给的一致）。"""
    return {
        "context": [],
        "upstream": {},
        "upstream_json": {},
        "usage": {"prompt_tokens": 0, "completion_tokens": 0},
        "visits": {},
    }


async def _run_graph(definition: WorkflowDefinition, ops: FakeOps, hub: FakeHub):
    """构图并跑完，返回最终状态。"""
    graph = build_run_graph(definition, _runner(definition, ops, hub))
    return await graph.ainvoke(_initial())


def test_new_templates_have_no_graph_issues():
    """五个新模板都过唯一一份图规则：没有孤立节点、环、汇聚形状等问题。"""
    for template_id in NEW_TEMPLATES:
        payload = build_template_definition(template_id, "demo")
        assert payload is not None
        issues = collect_graph_issues(payload)
        assert issues == [], [i.message for i in issues]


def test_parallel_debate_runs_fork_join_judge():
    """辩论模板：fork 之后正 / 反两路都跑，join 只跑一次，最后才轮到裁判。"""
    import asyncio

    definition = _definition("parallel_debate")
    ops = FakeOps()
    hub = FakeHub()
    state = asyncio.run(_run_graph(definition, ops, hub))

    # 并行节点不调模型（不进 ops.ran），它的经过看事件。
    started = [p.get("node") for ev, p in hub.events if ev == "node_start"]
    assert started[0] == "fork"
    assert started[-1] == "judge"
    assert started.count("fork") == 1
    assert started.count("join") == 1
    assert started.count("judge") == 1
    # 正反两路都在汇聚之前跑完，而且各只跑一次。
    assert ops.ran.count("pro") == 1 and ops.ran.count("con") == 1
    assert started.index("pro") < started.index("join")
    assert started.index("con") < started.index("join")
    assert set(state["upstream"]) >= {"pro", "con", "verdict"}


def test_translate_review_runs_three_steps_in_order():
    """翻译 → 校对 → 定稿：三段串行，后一步看得到前一步的产出。"""
    import asyncio

    definition = _definition("translate_review")
    ops = FakeOps()
    state = asyncio.run(_run_graph(definition, ops, FakeHub()))

    assert ops.ran == ["translate", "proofread", "finalize"]
    assert set(state["upstream"]) == {"translation", "proofread", "final"}
    # 校对节点拿到的输入里有上游译文（inputTemplate 的 {{upstream}} 渲染）。
    assert "输出-translate" in ops.rendered[1]
    assert "输出-proofread" in ops.rendered[2]


def test_meeting_minutes_runs_points_actions_minutes():
    """会议纪要：要点 → 待办 → 成稿，顺序固定。"""
    import asyncio

    definition = _definition("meeting_minutes")
    ops = FakeOps()
    state = asyncio.run(_run_graph(definition, ops, FakeHub()))

    assert ops.ran == ["points", "actions", "minutes"]
    assert set(state["upstream"]) == {"points", "actions", "minutes"}


def test_triage_dispatch_runs_only_the_chosen_candidate():
    """工单分拣：调度节点选 tech，就只跑 tech 一个下游，跑完即结束。"""
    import asyncio

    definition = _definition("triage_dispatch")
    ops = FakeOps(nexts=["tech"])
    state = asyncio.run(_run_graph(definition, ops, FakeHub()))

    assert ops.ran == ["route", "tech"]
    assert state["upstream_json"]["route"]["next"] == "tech"
    assert "refund_reply" not in state["upstream"]
    assert "other_reply" not in state["upstream"]


def test_triage_dispatch_candidates_are_the_three_handlers():
    """三个候选就是调度节点的三条无条件出边（V4.35 的候选名单口径）。"""
    definition = _definition("triage_dispatch")
    route = definition.node_by_id("route")
    assert route.is_dispatcher
    assert route.prompt  # 调度策略写在 prompt 里
    candidates = [e.to for e in definition.edges if e.from_ == "route"]
    assert candidates == ["refund", "tech", "other"]
    assert all(not e.when for e in definition.edges if e.from_ == "route")
    labels = {n.id: n.label for n in definition.nodes}
    assert labels["refund"] == "退款处理"
    assert labels["tech"] == "技术支持"
    assert labels["other"] == "其他咨询"


def test_approval_rework_sends_rejections_back_to_draft():
    """审批驳回打回：rejectTarget 指向初稿节点，审批与初稿的说明都提到驳回意见。"""
    definition = _definition("approval_rework")
    review = definition.node_by_id("review")
    assert review.is_approval
    assert review.rejectTarget == "draft"
    assert "驳回" in review.prompt
    draft = definition.node_by_id("draft")
    assert draft.agentOverrides is not None
    assert "驳回意见" in draft.agentOverrides.systemPrompt
    assert definition.maxLoops == 3
    # 环由「带 rejectTarget 的审批节点」兜住：配置期放行，构图也不报错。
    payload = build_template_definition("approval_rework", "demo")
    assert collect_graph_issues(payload) == []
    graph = build_run_graph(definition, _runner(definition, FakeOps(), FakeHub()))
    assert graph is not None
