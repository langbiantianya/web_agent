"""V4.34：并行节点（parallel）与「循环到条件满足退出」（条件环 + visits 计数）。

两件事要钉住的命题：

1. **并行节点**：`type=parallel` 是控制流网关——多条无条件出边并行分叉，
   多条入边并行汇聚（等所有分支跑完只执行一次再继续）。汇聚节点「只跑一次」
   靠 LangGraph 的 ``defer=True``：分支长度不同时（a→b→c→join 与 a→e→join）
   没有它 join 会被触发两次；
2. **循环达到条件退出**：环上有 ``when`` 条件边的「条件环」在配置期放行，
   ``when`` 的作用域多了 ``visits.<节点id>``（该节点已执行次数）；条件一直不
   满足时仍由 ``maxLoops`` 兜底抛 ``LoopLimitExceeded``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from app.core.run_graph import LoopLimitExceeded, NodeRunner, build_run_graph, recursion_limit
from app.core.workflow_def import WorkflowDefinition, WorkflowNode, collect_graph_issues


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
    """记录节点执行轨迹的假编排器动作；``script`` 给某些节点指定产出文案。"""

    def __init__(self, script: dict[str, list[str]] | None = None) -> None:
        """``script`` 是 节点 id → 每次产出文本 的队列（用完回落到默认文案）。"""
        self.ran: list[str] = []
        self.rendered: list[str] = []
        self.persisted: list[tuple[str, str]] = []
        self.script = {k: list(v) for k, v in (script or {}).items()}

    async def set_current_node(self, run_id: int, node_id: str) -> None:
        """空操作。"""

    async def run_with_retry(
        self, run_id: int, node: WorkflowNode, agent: Any,
        context: list[dict], rendered_input: str, user_input: str = "",
    ) -> FakeResult:
        """记录跑过哪个节点，按 ``script`` 排队给出产出。"""
        self.ran.append(node.id)
        self.rendered.append(rendered_input)
        queue = self.script.get(node.id)
        text = queue.pop(0) if queue else f"输出-{node.id}"
        return FakeResult(text=text)

    async def persist_message(
        self, run_id: int, conversation_id: int, agent_code: str, text: str
    ) -> None:
        """记录落库的消息。"""
        self.persisted.append((agent_code, text))

    async def finish_approval_step(
        self, run_id: int, node_id: str, approved: bool, comment: str
    ) -> None:
        """本组用例不涉及审批。"""

    async def finish_interact_step(
        self, run_id: int, node_id: str, value: str, label: str, answered_by: str
    ) -> None:
        """本组用例不涉及交互。"""


def _run(definition: WorkflowDefinition, ops: FakeOps, hub: FakeHub):
    """按 definition 装配一个 NodeRunner（每个 agentCode 一个假 Agent）。"""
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
    graph = build_run_graph(definition, _run(definition, ops, hub))
    return await graph.ainvoke(
        _initial(), {"recursion_limit": recursion_limit(definition)}
    )


# ---------------------------------------------------------------- 并行节点：配置期


def test_parallel_fork_and_join_is_a_valid_graph():
    """draft → fork(parallel) → a / b → join(parallel) → done 是合法 DAG。"""
    model = WorkflowDefinition.model_validate({
        "entry": "draft",
        "nodes": [
            {"id": "draft", "agentCode": "x", "outputKey": "draft"},
            {"id": "fork", "type": "parallel"},
            {"id": "a", "agentCode": "x", "outputKey": "a_out"},
            {"id": "b", "agentCode": "x", "outputKey": "b_out"},
            {"id": "join", "type": "parallel"},
            {"id": "done", "agentCode": "x"},
        ],
        "edges": [
            {"from": "draft", "to": "fork"},
            {"from": "fork", "to": "a"},
            {"from": "fork", "to": "b"},
            {"from": "a", "to": "join"},
            {"from": "b", "to": "join"},
            {"from": "join", "to": "done"},
        ],
    })
    assert model.node_by_id("fork").is_parallel is True
    assert model.node_by_id("fork").needs_agent is False


def test_parallel_node_rejects_agent_code():
    """并行节点不调模型，带 agentCode 是配置错误。"""
    with pytest.raises(ValueError, match="agentCode"):
        WorkflowDefinition.model_validate({
            "nodes": [{"id": "p", "type": "parallel", "agentCode": "x"}],
        })


def test_parallel_node_rejects_prompt():
    """并行节点没有可展示的提问/说明，写 prompt 一律拒绝。"""
    with pytest.raises(ValueError, match="prompt"):
        WorkflowDefinition.model_validate({
            "nodes": [{"id": "p", "type": "parallel", "prompt": "hi"}],
        })


def test_parallel_node_needs_two_branches():
    """一进一出的并行节点什么也不做，保存期拦下。"""
    issues = collect_graph_issues({
        "entry": "a",
        "nodes": [
            {"id": "a", "agentCode": "x"},
            {"id": "p", "type": "parallel"},
            {"id": "b", "agentCode": "x"},
        ],
        "edges": [{"from": "a", "to": "p"}, {"from": "p", "to": "b"}],
    })
    assert any("并行节点 p" in i.message for i in issues)
    assert any(i.node_ids == ("p",) for i in issues)


def test_parallel_join_with_conditional_incoming_still_rejected():
    """汇聚节点入边混条件边的老规则对并行节点同样生效。"""
    issues = collect_graph_issues({
        "entry": "f",
        "nodes": [
            {"id": "f", "agentCode": "x"},
            {"id": "a", "agentCode": "x"},
            {"id": "b", "agentCode": "x"},
            {"id": "j", "type": "parallel"},
        ],
        "edges": [
            {"from": "f", "to": "a"},
            {"from": "f", "to": "b"},
            {"from": "a", "to": "j"},
            {"from": "b", "to": "j", "when": "true"},
        ],
    })
    assert any("是汇聚节点" in i.message and i.node_ids == ("j",) for i in issues)


# ---------------------------------------------------------------- 并行节点：运行期


async def test_parallel_fork_runs_both_branches_and_join_once():
    """分叉的两条分支都跑，汇聚节点只跑一次且看得到两条产出。"""
    definition = WorkflowDefinition.model_validate({
        "entry": "draft",
        "nodes": [
            {"id": "draft", "agentCode": "x", "outputKey": "draft"},
            {"id": "fork", "type": "parallel"},
            {"id": "a", "agentCode": "x", "outputKey": "a_out"},
            {"id": "b", "agentCode": "x", "outputKey": "b_out"},
            {"id": "join", "type": "parallel"},
            {"id": "done", "agentCode": "x", "outputKey": "final"},
        ],
        "edges": [
            {"from": "draft", "to": "fork"},
            {"from": "fork", "to": "a"},
            {"from": "fork", "to": "b"},
            {"from": "a", "to": "join"},
            {"from": "b", "to": "join"},
            {"from": "join", "to": "done"},
        ],
    })
    ops, hub = FakeOps(), FakeHub()
    out = await _run_graph(definition, ops, hub)

    # 并行节点不调模型：它们只发 node_start / node_end 事件。
    started = [d["node"] for ev, d in hub.events if ev == "node_start"]
    ended = [d["node"] for ev, d in hub.events if ev == "node_end"]
    assert started.count("fork") == 1 and started.count("join") == 1
    assert ended.count("join") == 1
    # 两个分支都跑了、下游 done 只跑一次、且看得到两条分支的产出。
    assert set(ops.ran) == {"draft", "a", "b", "done"}
    assert ops.ran.count("done") == 1
    done_input = ops.rendered[ops.ran.index("done")]
    assert "输出-a" in done_input and "输出-b" in done_input
    assert out["upstream"]["a_out"] == "输出-a"
    assert out["upstream"]["b_out"] == "输出-b"
    # fork / join 在 done 之前（先分叉再汇聚）。
    assert started.index("fork") < started.index("join") < started.index("done")


async def test_uneven_branches_join_runs_only_once():
    """两条分支长度不同，汇聚节点也只跑一次（defer 修复双触发）。"""
    definition = WorkflowDefinition.model_validate({
        "entry": "root",
        "nodes": [
            {"id": "root", "agentCode": "x", "outputKey": "root"},
            {"id": "b", "agentCode": "x", "outputKey": "b_out"},
            {"id": "c", "agentCode": "x", "outputKey": "c_out"},
            {"id": "e", "agentCode": "x", "outputKey": "e_out"},
            {"id": "join", "agentCode": "x", "outputKey": "joined"},
        ],
        "edges": [
            {"from": "root", "to": "b"},
            {"from": "root", "to": "e"},
            {"from": "b", "to": "c"},
            {"from": "c", "to": "join"},
            {"from": "e", "to": "join"},
        ],
    })
    ops = FakeOps()
    out = await _run_graph(definition, ops, FakeHub())

    assert ops.ran.count("join") == 1
    joined_input = ops.rendered[ops.ran.index("join")]
    assert "输出-c" in joined_input and "输出-e" in joined_input
    assert out["upstream"]["joined"] == "输出-join"


# ---------------------------------------------------------------- 循环：配置期


def test_conditional_cycle_is_allowed():
    """环上有 when 条件边 → 条件环放行（循环到条件满足退出）。"""
    model = WorkflowDefinition.model_validate({
        "entry": "draft",
        "nodes": [
            {"id": "draft", "agentCode": "x", "outputKey": "draft"},
            {"id": "review", "agentCode": "x", "outputKey": "review"},
            {"id": "done", "agentCode": "x"},
        ],
        "edges": [
            {"from": "draft", "to": "review"},
            {"from": "review", "to": "draft",
             "when": 'not contains(upstream.review, "通过")'},
            {"from": "review", "to": "done",
             "when": 'contains(upstream.review, "通过")'},
        ],
    })
    assert model.node_by_id("review").outputKey == "review"


def test_loop_header_with_entry_and_back_edge_is_not_a_fanin():
    """循环体首节点：入口边 + 环尾条件回边，不该被判成「入边混条件边」。"""
    model = WorkflowDefinition.model_validate({
        "entry": "prep",
        "nodes": [
            {"id": "prep", "agentCode": "x"},
            {"id": "draft", "agentCode": "x", "outputKey": "draft"},
            {"id": "review", "agentCode": "x", "outputKey": "review"},
            {"id": "done", "agentCode": "x"},
        ],
        "edges": [
            {"from": "prep", "to": "draft"},
            {"from": "draft", "to": "review"},
            {"from": "review", "to": "draft",
             "when": 'contains(upstream.review, "重做")'},
            {"from": "review", "to": "done",
             "when": 'contains(upstream.review, "通过")'},
        ],
    })
    assert model.entry_id == "prep"


def test_visits_counter_referenced_in_condition():
    """when 可以引用 visits.<节点id> 做循环次数上限。"""
    model = WorkflowDefinition.model_validate({
        "entry": "draft",
        "nodes": [
            {"id": "draft", "agentCode": "x"},
            {"id": "review", "agentCode": "x", "outputKey": "review"},
            {"id": "done", "agentCode": "x"},
        ],
        "edges": [
            {"from": "draft", "to": "review"},
            {"from": "review", "to": "draft", "when": "visits.review < 3"},
            {"from": "review", "to": "done", "when": "visits.review >= 3"},
        ],
    })
    assert model.maxLoops == 3


def test_visits_unknown_node_rejected():
    """visits.<拼错的节点 id> 保存期就拦下，而不是运行期安静地求值为假。"""
    issues = collect_graph_issues({
        "entry": "a",
        "nodes": [
            {"id": "a", "agentCode": "x"},
            {"id": "b", "agentCode": "x"},
        ],
        "edges": [
            {"from": "a", "to": "b"},
            {"from": "b", "to": "a", "when": "visits.nope < 3"},
        ],
    })
    assert any("visits.nope" in i.message for i in issues)


def test_visits_only_one_level():
    """visits 只有一层（节点 id），visits.a.b 是写错了。"""
    issues = collect_graph_issues({
        "entry": "a",
        "nodes": [{"id": "a", "agentCode": "x"}, {"id": "b", "agentCode": "x"}],
        "edges": [
            {"from": "a", "to": "b"},
            {"from": "b", "to": "a", "when": "visits.a.count < 3"},
        ],
    })
    assert any("visits 只支持一层" in i.message for i in issues)


# ---------------------------------------------------------------- 循环：运行期


async def test_loop_exits_when_condition_met():
    """条件未满足时回到 draft 重写；审核通过后走到 done 退出循环。"""
    definition = WorkflowDefinition.model_validate({
        "entry": "draft",
        "nodes": [
            {"id": "draft", "agentCode": "x", "outputKey": "draft"},
            {"id": "review", "agentCode": "x", "outputKey": "review"},
            {"id": "done", "agentCode": "x", "outputKey": "final"},
        ],
        "edges": [
            {"from": "draft", "to": "review"},
            {"from": "review", "to": "draft",
             "when": 'not contains(upstream.review, "通过")'},
            {"from": "review", "to": "done",
             "when": 'contains(upstream.review, "通过")'},
        ],
        "maxLoops": 5,
    })
    ops = FakeOps(script={"review": ["需要重做：细节不足", "审核通过"]})
    out = await _run_graph(definition, ops, FakeHub())

    assert ops.ran == ["draft", "review", "draft", "review", "done"]
    assert out["upstream"]["final"] == "输出-done"


async def test_loop_uses_visits_counter_to_cap_iterations():
    """visits.<节点id> 参与条件：第 2 次审核后无条件退出（即使审核仍不通过）。"""
    definition = WorkflowDefinition.model_validate({
        "entry": "draft",
        "nodes": [
            {"id": "draft", "agentCode": "x", "outputKey": "draft"},
            {"id": "review", "agentCode": "x", "outputKey": "review"},
            {"id": "done", "agentCode": "x"},
        ],
        "edges": [
            {"from": "draft", "to": "review"},
            {"from": "review", "to": "draft", "when": "visits.review < 2"},
            {"from": "review", "to": "done", "when": "visits.review >= 2"},
        ],
        "maxLoops": 4,
    })
    ops = FakeOps(script={"review": ["不通过", "不通过"]})
    await _run_graph(definition, ops, FakeHub())

    assert ops.ran == ["draft", "review", "draft", "review", "done"]


async def test_loop_never_exiting_hits_max_loops():
    """条件永远成立（一直回炉）→ 超过 maxLoops 抛 LoopLimitExceeded。"""
    definition = WorkflowDefinition.model_validate({
        "entry": "draft",
        "nodes": [
            {"id": "draft", "agentCode": "x", "outputKey": "draft"},
            {"id": "review", "agentCode": "x", "outputKey": "review"},
        ],
        "edges": [
            {"from": "draft", "to": "review"},
            {"from": "review", "to": "draft", "when": "true"},
        ],
        "maxLoops": 2,
    })
    ops = FakeOps()
    with pytest.raises(LoopLimitExceeded) as excinfo:
        await _run_graph(definition, ops, FakeHub())

    assert "maxLoops=2" in str(excinfo.value)
    assert ops.ran.count("draft") == 2


async def test_parallel_loop_joins_each_round_and_exits_by_visits():
    """并行节点 + 条件循环：每轮 fork 两条分支 → join 汇聚 → 按 visits 退出。"""
    definition = WorkflowDefinition.model_validate({
        "entry": "plan",
        "nodes": [
            {"id": "plan", "agentCode": "x"},
            {"id": "fork", "type": "parallel"},
            {"id": "a", "agentCode": "x", "outputKey": "a_out"},
            {"id": "b", "agentCode": "x", "outputKey": "b_out"},
            {"id": "join", "type": "parallel"},
            {"id": "done", "agentCode": "x"},
        ],
        "edges": [
            {"from": "plan", "to": "fork"},
            {"from": "fork", "to": "a"},
            {"from": "fork", "to": "b"},
            {"from": "a", "to": "join"},
            {"from": "b", "to": "join"},
            {"from": "join", "to": "plan", "when": "visits.plan < 2"},
            {"from": "join", "to": "done", "when": "visits.plan >= 2"},
        ],
        "maxLoops": 3,
    })
    ops, hub = FakeOps(), FakeHub()
    await _run_graph(definition, ops, hub)

    started = [d["node"] for ev, d in hub.events if ev == "node_start"]
    assert started.count("plan") == 2
    assert started.count("fork") == 2
    assert started.count("join") == 2
    assert ops.ran.count("a") == ops.ran.count("b") == 2
    assert started[-1] == "done"
