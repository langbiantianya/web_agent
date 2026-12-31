"""V4.33：用户交互节点（interact）、审批驳回打回（rejectTarget）、调度智能体（dispatcher）。

三件事分别要钉住的命题：

1. **interact**：走到它时图挂起（``__interrupt__`` 里带 kind=interact 与选项），
   回答后答案进 ``upstream``（文本）与 ``upstream_json``（结构化），下游照常读；
2. **rejectTarget**：驳回不再一律终止——驳回意见进 ``upstream``、图被送回目标
   节点重做，重做到超过 ``maxLoops`` 才失败（``LoopLimitExceeded``）；
3. **dispatcher**：LLM 输出 ``{"next": ...}``，图按它选下一站或结束；给了不在
   候选名单里的 next 直接报错。

用真实的 LangGraph + 真实的 SQLite checkpointer（与 test_approval.py 同一套路）。
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from langgraph.types import Command

from app.core.checkpoint import checkpoint_config
from app.core.orchestrator import extract_interrupt
from app.core.run_graph import LoopLimitExceeded, NodeRunner, build_run_graph, recursion_limit
from app.core.workflow_def import GraphIssue, WorkflowDefinition, WorkflowNode, collect_graph_issues


@dataclass
class FakeAgent:
    """``Agent`` 行的最小替身——节点只读 ``model``。"""

    model: str = "fake-model"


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
        """本组用例不测取消。"""
        return False


class FakeOps:
    """记录节点执行轨迹的假编排器动作。"""

    def __init__(self, nexts: list[str] | None = None) -> None:
        """记录执行轨迹；``nexts`` 是调度节点依次给出的 next。"""
        self.ran: list[str] = []
        self.persisted: list[tuple[str, str]] = []
        self.approvals: list[tuple[str, bool, str]] = []
        self.interactions: list[tuple[str, str, str, str]] = []
        self.nexts = list(nexts or [])

    async def set_current_node(self, run_id: int, node_id: str) -> None:
        """空操作。"""

    async def run_with_retry(
        self, run_id: int, node: WorkflowNode, agent: Any,
        context: list[dict], rendered_input: str, user_input: str = "",
    ) -> FakeResult:
        """记录跑过哪个节点；调度节点按 ``nexts`` 给出 JSON 结论。"""
        self.ran.append(node.id)
        if node.is_dispatcher:
            nxt = self.nexts.pop(0) if self.nexts else "END"
            return FakeResult(
                text=f'{{"next": "{nxt}", "reason": "测试"}}',
                response_format="json",
                json_value={"next": nxt, "reason": "测试"},
            )
        return FakeResult(text=f"输出-{node.id}")

    async def persist_message(
        self, run_id: int, conversation_id: int, agent_code: str, text: str
    ) -> None:
        """记录落库的消息。"""
        self.persisted.append((agent_code, text))

    async def finish_approval_step(
        self, run_id: int, node_id: str, approved: bool, comment: str
    ) -> None:
        """记录审批节点的收尾。"""
        self.approvals.append((node_id, approved, comment))

    async def finish_interact_step(
        self, run_id: int, node_id: str, value: str, label: str, answered_by: str
    ) -> None:
        """记录交互节点的收尾。"""
        self.interactions.append((node_id, value, label, answered_by))


async def _saver(tag: int):
    """建一个临时 SQLite checkpointer（真实 saver，不用 mock）。"""
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    path = Path(tempfile.gettempdir()) / f"wa_v433_test_{tag}.db"
    if path.exists():
        path.unlink()
    cm = AsyncSqliteSaver.from_conn_string(str(path))
    saver = await cm.__aenter__()
    await saver.setup()
    return cm, saver


def _run(definition: WorkflowDefinition, ops: FakeOps, hub: FakeHub, run_id: int = 1):
    """按 definition 装配一个 NodeRunner（每个 agentCode 一个假 Agent）。"""
    agents = {n.agentCode: FakeAgent() for n in definition.nodes if n.needs_agent}
    return NodeRunner(
        run_id=run_id,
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
    }


# ------------------------------------------------------------------ 配置期校验


def test_interact_node_requires_prompt():
    """交互节点必须写提问——用户不知道要回答什么。"""
    with pytest.raises(ValueError, match="prompt"):
        WorkflowDefinition.model_validate({
            "nodes": [{"id": "ask", "type": "interact"}],
        })


def test_interact_node_rejects_agent_code():
    """交互节点不调模型，带 agentCode 是配置错误。"""
    with pytest.raises(ValueError, match="agentCode"):
        WorkflowDefinition.model_validate({
            "nodes": [{
                "id": "ask", "type": "interact", "prompt": "选？", "agentCode": "a1",
            }],
        })


def test_interact_without_free_text_needs_options():
    """关掉自由输入就必须给选项——否则用户无从回答。"""
    with pytest.raises(ValueError, match="至少要配置一个选项"):
        WorkflowDefinition.model_validate({
            "nodes": [{
                "id": "ask", "type": "interact", "prompt": "选？", "allowFreeText": False,
            }],
        })


def test_interact_duplicate_option_values_rejected():
    """选项 value 重复会让「用户选了哪个」无法区分。"""
    with pytest.raises(ValueError, match="重复"):
        WorkflowDefinition.model_validate({
            "nodes": [{
                "id": "ask",
                "type": "interact",
                "prompt": "选？",
                "options": [{"value": "a"}, {"value": "a"}],
            }],
        })


def test_options_only_allowed_on_interact():
    """agent 节点配 options 要被拒，而不是保存成功后被静默忽略。"""
    with pytest.raises(ValueError, match="options"):
        WorkflowDefinition.model_validate({
            "nodes": [{
                "id": "a", "agentCode": "x", "options": [{"value": "a"}],
            }],
        })


def test_dispatcher_requires_agent_code():
    """调度节点也要调模型，必须有 agentCode。"""
    with pytest.raises(ValueError, match="agentCode"):
        WorkflowDefinition.model_validate({
            "nodes": [{"id": "d", "type": "dispatcher"}],
        })


def test_reject_target_only_allowed_on_approval():
    """rejectTarget 只属于审批节点。"""
    with pytest.raises(ValueError, match="rejectTarget"):
        WorkflowDefinition.model_validate({
            "nodes": [{"id": "a", "agentCode": "x", "rejectTarget": "b"},
                      {"id": "b", "agentCode": "y"}],
            "edges": [{"from": "a", "to": "b"}],
        })


def test_reject_target_cannot_point_to_self():
    """指向自己的 rejectTarget 是原地打转。"""
    with pytest.raises(ValueError, match="rejectTarget"):
        WorkflowDefinition.model_validate({
            "nodes": [{"id": "gate", "type": "approval", "prompt": "批？",
                       "rejectTarget": "gate"}],
        })


def test_reject_target_must_exist():
    """rejectTarget 指向不存在的节点——保存期就拦下。"""
    definition = {
        "entry": "a",
        "nodes": [
            {"id": "a", "agentCode": "x"},
            {"id": "gate", "type": "approval", "prompt": "批？", "rejectTarget": "nope"},
        ],
        "edges": [{"from": "a", "to": "gate"}],
    }
    issues = collect_graph_issues(definition)
    assert any("rejectTarget" in i.message and "nope" in i.message for i in issues)


def test_dispatcher_needs_outgoing_edges():
    """调度节点没有出边 = 永远只能结束流程，当配置错误拦下。"""
    definition = {
        "entry": "d",
        "nodes": [
            {"id": "d", "type": "dispatcher", "agentCode": "x"},
            {"id": "w", "agentCode": "x"},
        ],
        "edges": [{"from": "w", "to": "d"}],
    }
    issues = collect_graph_issues(definition)
    assert any("调度节点 d 至少要有一条出边" in i.message for i in issues)


def test_dispatcher_outgoing_when_rejected():
    """调度节点的出边不能写 when：下一步是模型说了算。"""
    definition = {
        "entry": "d",
        "nodes": [
            {"id": "d", "type": "dispatcher", "agentCode": "x"},
            {"id": "w", "agentCode": "x"},
        ],
        "edges": [{"from": "d", "to": "w", "when": "true"}],
    }
    issues = collect_graph_issues(definition)
    assert any("不能写 when" in i.message for i in issues)


def test_cycle_through_reject_target_is_allowed():
    """驳回打回造出来的环是受控回路，保存期放行。"""
    model = WorkflowDefinition.model_validate({
        "entry": "work",
        "nodes": [
            {"id": "work", "agentCode": "x", "outputKey": "draft"},
            {"id": "gate", "type": "approval", "prompt": "过吗？", "rejectTarget": "work"},
            {"id": "done", "agentCode": "x"},
        ],
        "edges": [
            {"from": "work", "to": "gate"},
            {"from": "gate", "to": "done"},
        ],
    })
    assert model.node_by_id("gate").rejectTarget == "work"


def test_cycle_through_dispatcher_is_allowed():
    """调度智能体的 hub-and-spoke 回路同样放行。"""
    WorkflowDefinition.model_validate({
        "entry": "d",
        "nodes": [
            {"id": "d", "type": "dispatcher", "agentCode": "x"},
            {"id": "w", "agentCode": "x"},
        ],
        "edges": [{"from": "d", "to": "w"}, {"from": "w", "to": "d"}],
    })


def test_cycle_without_control_node_still_rejected():
    """既没有回路控制节点、也没有条件边的无条件环仍然拒绝。

    （V4.34 起「环上有 when 条件边」的条件环已放行，见
    ``tests/test_workflow_v434.py``；这里钉住的是无条件死循环。）
    """
    with pytest.raises(ValueError, match="环"):
        WorkflowDefinition.model_validate({
            "entry": "a",
            "nodes": [
                {"id": "a", "agentCode": "x", "outputKey": "a_out"},
                {"id": "b", "agentCode": "x"},
            ],
            "edges": [
                {"from": "a", "to": "b"},
                {"from": "b", "to": "a"},
            ],
        })


def test_max_loops_default_and_bounds():
    """maxLoops 默认 3，允许 1..20。"""
    d = WorkflowDefinition.model_validate({"nodes": [{"id": "a", "agentCode": "x"}]})
    assert d.maxLoops == 3
    with pytest.raises(ValueError):
        WorkflowDefinition.model_validate({
            "maxLoops": 0, "nodes": [{"id": "a", "agentCode": "x"}],
        })


def test_recursion_limit_covers_loops():
    """recursion_limit 要按 maxLoops 放宽，否则 LangGraph 的兜底会抢在
    LoopLimitExceeded 前面抛一个没头没尾的 GraphRecursionError。"""
    d = WorkflowDefinition.model_validate({
        "maxLoops": 4,
        "nodes": [{"id": "a", "agentCode": "x"}, {"id": "b", "agentCode": "x"}],
        "edges": [{"from": "a", "to": "b"}],
    })
    assert recursion_limit(d) >= len(d.nodes) * 4


# ------------------------------------------------------------------ interact


def _interact_definition() -> WorkflowDefinition:
    """交互节点 → 普通节点。"""
    return WorkflowDefinition.model_validate({
        "entry": "ask",
        "nodes": [
            {
                "id": "ask",
                "type": "interact",
                "label": "确认风格",
                "prompt": "想要什么风格？",
                "outputKey": "choice",
                "options": [
                    {"value": "noir", "label": "黑色幽默", "description": "冷峻讽刺"},
                    {"value": "warm", "label": "温情"},
                ],
            },
            {"id": "write", "agentCode": "a1", "outputKey": "draft"},
        ],
        "edges": [{"from": "ask", "to": "write"}],
        "inputTemplate": "问：{{user_input}}\n上游：{{upstream}}",
    })


async def test_interact_node_interrupts_with_options():
    """走到交互节点时图挂起，载荷带 kind=interact 与选项。"""
    cm, saver = await _saver(101)
    try:
        ops, hub = FakeOps(), FakeHub()
        definition = _interact_definition()
        graph = build_run_graph(definition, _run(definition, ops, hub), checkpointer=saver)
        state = await graph.ainvoke(_initial(), checkpoint_config(101, recursion_limit(definition)))

        paused = extract_interrupt(state)
        assert paused is not None, "交互节点没有挂起"
        assert paused["kind"] == "interact"
        assert paused["node"] == "ask"
        assert paused["prompt"] == "想要什么风格？"
        assert [o["value"] for o in paused["options"]] == ["noir", "warm"]
        assert paused["allowFreeText"] is True
        assert ops.ran == [], "挂起时不该跑下游节点"
    finally:
        await cm.__aexit__(None, None, None)


async def test_interact_resume_writes_answer_and_event():
    """回答后：答案进 upstream（文本 + 结构化），下游继续跑，事件只发一条。"""
    cm, saver = await _saver(102)
    try:
        ops, hub = FakeOps(), FakeHub()
        definition = _interact_definition()
        graph = build_run_graph(definition, _run(definition, ops, hub), checkpointer=saver)
        config = checkpoint_config(102, recursion_limit(definition))
        await graph.ainvoke(_initial(), config)

        state = await graph.ainvoke(
            Command(resume={
                "value": "noir",
                "label": "黑色幽默",
                "freeText": False,
                "answeredBy": "user01",
            }),
            config,
        )

        assert ops.ran == ["write"]
        assert state["upstream"]["choice"] == "黑色幽默"
        assert state["upstream_json"]["choice"] == {
            "value": "noir", "label": "黑色幽默", "freeText": False,
        }
        assert ops.interactions == [("ask", "noir", "黑色幽默", "user01")]
        answered = [e for e in hub.events if e[0] == "interact_answered"]
        assert len(answered) == 1
        assert answered[0][1]["value"] == "noir"
        assert answered[0][1]["answeredBy"] == "user01"
    finally:
        await cm.__aexit__(None, None, None)


async def test_interact_free_text_answer():
    """自由填写：答案原文进 upstream。"""
    cm, saver = await _saver(103)
    try:
        ops, hub = FakeOps(), FakeHub()
        definition = _interact_definition()
        graph = build_run_graph(definition, _run(definition, ops, hub), checkpointer=saver)
        config = checkpoint_config(103, recursion_limit(definition))
        await graph.ainvoke(_initial(), config)
        state = await graph.ainvoke(
            Command(resume={
                "value": "我想要赛博朋克",
                "label": "我想要赛博朋克",
                "freeText": True,
                "answeredBy": "user01",
            }),
            config,
        )
        assert state["upstream"]["choice"] == "我想要赛博朋克"
        assert state["upstream_json"]["choice"]["freeText"] is True
    finally:
        await cm.__aexit__(None, None, None)


# ------------------------------------------------------------------ 驳回打回


def _reject_loop_definition(max_loops: int = 3) -> WorkflowDefinition:
    """work → gate(驳回打回 work) → done。"""
    return WorkflowDefinition.model_validate({
        "entry": "work",
        "maxLoops": max_loops,
        "nodes": [
            {"id": "work", "agentCode": "a1", "outputKey": "draft"},
            {
                "id": "gate",
                "type": "approval",
                "prompt": "这稿能发吗？",
                "outputKey": "gate_out",
                "rejectTarget": "work",
            },
            {"id": "done", "agentCode": "a2", "outputKey": "final"},
        ],
        "edges": [
            {"from": "work", "to": "gate"},
            {"from": "gate", "to": "done"},
        ],
        "inputTemplate": "问：{{user_input}}\n上游：{{upstream}}",
    })


async def test_reject_target_sends_run_back_and_does_not_terminate():
    """驳回 → 带着驳回意见回到 work 重做 → 再审批 → 通过 → 收尾。"""
    cm, saver = await _saver(201)
    try:
        ops, hub = FakeOps(), FakeHub()
        definition = _reject_loop_definition()
        graph = build_run_graph(definition, _run(definition, ops, hub), checkpointer=saver)
        config = checkpoint_config(201, recursion_limit(definition))

        await graph.ainvoke(_initial(), config)
        assert ops.ran == ["work"]

        # 第一次审批：驳回，意见是「结尾太仓促」
        state = await graph.ainvoke(
            Command(resume={"approved": False, "comment": "结尾太仓促", "decidedBy": "u1"}),
            config,
        )
        paused = extract_interrupt(state)
        assert paused is not None and paused["node"] == "gate", "驳回后应回到 gate 重新等审批"
        assert ops.ran == ["work", "work"], f"驳回没有打回 work：{ops.ran}"
        assert state["upstream"]["gate_out"] == "驳回意见：结尾太仓促"
        rejected = [e for e in hub.events if e[0] == "rejected"]
        assert len(rejected) == 1
        assert rejected[0][1]["rejectTarget"] == "work"

        # 第二次审批：通过 → 走到 done
        state = await graph.ainvoke(
            Command(resume={"approved": True, "comment": "可以发", "decidedBy": "u1"}),
            config,
        )
        assert extract_interrupt(state) is None
        assert ops.ran == ["work", "work", "done"]
        assert state["upstream"]["gate_out"] == "可以发"
        assert state["upstream"]["final"] == "输出-done"
        assert [e[0] for e in hub.events].count("approved") == 1
    finally:
        await cm.__aexit__(None, None, None)


async def test_reject_loop_stops_at_max_loops():
    """一直驳回：超过 maxLoops 抛 LoopLimitExceeded，而不是无限循环。"""
    cm, saver = await _saver(202)
    try:
        ops, hub = FakeOps(), FakeHub()
        definition = _reject_loop_definition(max_loops=2)
        graph = build_run_graph(definition, _run(definition, ops, hub), checkpointer=saver)
        config = checkpoint_config(202, recursion_limit(definition))

        await graph.ainvoke(_initial(), config)
        await graph.ainvoke(
            Command(resume={"approved": False, "comment": "再改", "decidedBy": "u1"}), config
        )  # → work 第 2 次 → gate 第 2 次
        with pytest.raises(LoopLimitExceeded) as excinfo:
            await graph.ainvoke(
                Command(resume={"approved": False, "comment": "还不行", "decidedBy": "u1"}),
                config,
            )
        assert excinfo.value.node_id == "work"
        assert "maxLoops=2" in str(excinfo.value)
        assert ops.ran == ["work", "work"], f"超限后不该再跑节点：{ops.ran}"
    finally:
        await cm.__aexit__(None, None, None)


# ------------------------------------------------------------------ dispatcher


def _dispatcher_definition(max_loops: int = 3) -> WorkflowDefinition:
    """dispatcher 在 write / review 之间派活，最后自己喊 END。"""
    return WorkflowDefinition.model_validate({
        "entry": "dispatch",
        "maxLoops": max_loops,
        "nodes": [
            {
                "id": "dispatch",
                "type": "dispatcher",
                "label": "总调度",
                "agentCode": "boss",
                "prompt": "改稿交回 write",
                "outputKey": "route",
            },
            {"id": "write", "label": "写作", "agentCode": "a1", "outputKey": "draft"},
            {"id": "review", "label": "审校", "agentCode": "a2", "outputKey": "final"},
        ],
        "edges": [
            {"from": "dispatch", "to": "write"},
            {"from": "dispatch", "to": "review"},
            {"from": "write", "to": "dispatch"},
            {"from": "review", "to": "dispatch"},
        ],
        "inputTemplate": "问：{{user_input}}\n上游：{{upstream}}",
    })


async def test_dispatcher_routes_by_model_decision_until_end():
    """模型说 write → 跑 write → 回 dispatch；说 review → 跑 review；说 END → 结束。"""
    cm, saver = await _saver(301)
    try:
        ops = FakeOps(nexts=["write", "review", "END"])
        hub = FakeHub()
        definition = _dispatcher_definition()
        graph = build_run_graph(definition, _run(definition, ops, hub), checkpointer=saver)
        config = checkpoint_config(301, recursion_limit(definition))

        state = await graph.ainvoke(_initial(), config)

        assert ops.ran == ["dispatch", "write", "dispatch", "review", "dispatch"]
        assert state["upstream_json"]["route"]["next"] == "END"
        assert state["upstream"]["draft"] == "输出-write"
        assert state["upstream"]["final"] == "输出-review"
        # 调度节点的 upstream 文本是给人看的一句话，而不是一坨 JSON
        assert "结束流程" in state["upstream"]["route"]
    finally:
        await cm.__aexit__(None, None, None)


async def test_dispatcher_decision_text_mentions_target_label():
    """调度结论的文本里带目标节点的展示名与理由，方便排队排查。"""
    cm, saver = await _saver(302)
    try:
        ops = FakeOps(nexts=["write", "END"])
        hub = FakeHub()
        definition = _dispatcher_definition()
        graph = build_run_graph(definition, _run(definition, ops, hub), checkpointer=saver)
        config = checkpoint_config(302, recursion_limit(definition))
        await graph.ainvoke(_initial(), config)
        # 调度节点每轮都会覆盖 upstream["route"]（最后一条是 END 的结论），
        # 中途那条「下一步 → 写作」在落库的上下文消息里能看到。
        texts = [text for _agent, text in ops.persisted]
        assert any("下一步 → 写作（write）" in text for text in texts), texts
        assert any("理由：测试" in text for text in texts), texts
    finally:
        await cm.__aexit__(None, None, None)


async def test_dispatcher_rejects_next_outside_candidates():
    """模型给了不在候选名单里的 next：抛错，而不是静默结束或跑飞。"""
    cm, saver = await _saver(303)
    try:
        ops = FakeOps(nexts=["nope"])
        hub = FakeHub()
        definition = _dispatcher_definition()
        graph = build_run_graph(definition, _run(definition, ops, hub), checkpointer=saver)
        config = checkpoint_config(303, recursion_limit(definition))
        with pytest.raises(ValueError, match="不在候选名单"):
            await graph.ainvoke(_initial(), config)
    finally:
        await cm.__aexit__(None, None, None)


def test_dispatcher_overrides_force_json_and_list_candidates():
    """调度节点合成的覆盖：强制 JSON + enum 列出候选 + 系统指令带候选名单。"""
    from app.core.run_graph import with_dispatcher_overrides

    definition = _dispatcher_definition()
    node = definition.node_by_id("dispatch")
    effective = with_dispatcher_overrides(node, definition)
    overrides = effective.agentOverrides
    assert overrides is not None
    assert overrides.responseFormat == "json"
    assert overrides.responseSchema["properties"]["next"]["enum"] == [
        "write", "review", "END",
    ]
    assert "write（写作）" in overrides.systemPrompt
    assert "改稿交回 write" in overrides.systemPrompt
    # 原节点不被就地改掉（definition 在多次循环与多个节点间共享）
    assert node.agentOverrides is None