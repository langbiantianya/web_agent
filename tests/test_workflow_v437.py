"""V4.37：短篇小说流程优化（审校报告 + 写作/审校条件环 + 定稿清理）。

钉住四件事：

1. ``short_story`` 模板仍是合法的受控图（审校回边是条件边，``maxLoops=3``）；
2. 审校「通过」时直接进定稿，不重复写初稿；
3. 审校「不通过」时带着意见回到 ``write``，通过后再进定稿；
4. 连续 3 轮不通过时，第 3 轮后不再回写，由 ``finalize`` 产出定稿再排版。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from app.core.run_graph import NodeRunner, build_run_graph
from app.core.workflow_def import WorkflowDefinition, WorkflowNode, collect_graph_issues
from app.core.workflow_templates import build_template_definition


@dataclass
class FakeAgent:
    """节点只读 ``model`` / ``description`` 的最小 Agent 替身。"""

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
    """记录事件；本组用例只看执行轨迹。"""

    def __init__(self) -> None:
        """初始化事件表。"""
        self.events: list[tuple[str, dict]] = []

    async def emit(self, run_id: int, event_type: Any, payload: dict) -> Any:
        """记一条事件并返回带 seq 的对象。"""
        self.events.append((str(getattr(event_type, "value", event_type)), payload))
        return type("E", (), {"seq": len(self.events)})()

    def is_cancelled(self, run_id: int) -> bool:
        """本组用例不测取消。"""
        return False


class FakeOps:
    """按 ``reviews`` 依次给审校结论，并记录节点执行顺序与渲染后的输入。"""

    def __init__(self, reviews: list[str]) -> None:
        """``reviews`` 是 review 节点每次要输出的文本。"""
        self.reviews = list(reviews)
        self.ran: list[str] = []
        self.rendered: list[tuple[str, str]] = []

    async def set_current_node(self, run_id: int, node_id: str) -> None:
        """空操作。"""

    async def run_with_retry(
        self,
        run_id: int,
        node: WorkflowNode,
        agent: Any,
        context: list[dict],
        rendered_input: str,
        user_input: str = "",
    ) -> FakeResult:
        """记录节点；review 按队列给结论，其它节点给可区分文本。"""
        self.ran.append(node.id)
        self.rendered.append((node.id, rendered_input))
        if node.id == "review":
            return FakeResult(text=self.reviews.pop(0))
        if node.id == "worldbuild":
            return FakeResult(text="## 标题\n测试标题\n## 设定\n测试设定")
        if node.id == "write":
            return FakeResult(text=f"# 测试标题\n\n第 {self.ran.count('write')} 版初稿")
        if node.id == "finalize":
            return FakeResult(text="# 测试标题\n\n最终定稿正文")
        if node.id == "format":
            return FakeResult(text="# 测试标题\n\n最终 Markdown")
        return FakeResult(text=f"输出-{node.id}")

    async def persist_message(
        self, run_id: int, conversation_id: int, agent_code: str, text: str
    ) -> None:
        """本组用例不看落库消息。"""

    async def finish_approval_step(
        self, run_id: int, node_id: str, approved: bool, comment: str
    ) -> None:
        """本组用例的测试图不含审批节点。"""

    async def finish_interact_step(
        self, run_id: int, node_id: str, value: str, label: str, answered_by: str
    ) -> None:
        """本组用例不涉及交互。"""


def _loop_definition() -> WorkflowDefinition:
    """取模板定义并去掉前面的设定/审批节点，让图从 ``write`` 开始跑。"""
    payload = build_template_definition("short_story", "demo")
    assert payload is not None
    assert collect_graph_issues(payload) == []
    filtered = {
        **payload,
        "entry": "write",
        "nodes": [
            node
            for node in payload["nodes"]
            if node["id"] not in {"worldbuild", "confirm"}
        ],
        "edges": [
            edge
            for edge in payload["edges"]
            if edge["from"] not in {"worldbuild", "confirm"}
            and edge["to"] not in {"worldbuild", "confirm"}
        ],
    }
    return WorkflowDefinition.model_validate(filtered)


def _run(reviews: list[str]) -> tuple[dict, FakeOps]:
    """用假 Agent 跑一遍审校回环，返回最终状态与操作记录。"""
    definition = _loop_definition()
    agents = {n.agentCode: FakeAgent() for n in definition.nodes if n.needs_agent}
    ops = FakeOps(reviews)
    hub = FakeHub()
    runner = NodeRunner(
        run_id=1,
        conversation_id=1,
        definition=definition,
        agents=agents,
        user_input="写一个关于秋天的短篇",
        hub=hub,
        ops=ops,
    )
    graph = build_run_graph(definition, runner)
    state = asyncio.run(
        graph.ainvoke(
            {
                "context": [],
                "upstream": {},
                "upstream_json": {},
                "usage": {"prompt_tokens": 0, "completion_tokens": 0},
                "visits": {},
                "decisions": {},
            }
        )
    )
    return state, ops


def test_short_story_template_has_controlled_review_loop() -> None:
    """模板含条件回边 review→write 与退出边 review→finalize，maxLoops 为 3。"""
    payload = build_template_definition("short_story", "demo")
    assert payload is not None
    assert collect_graph_issues(payload) == []
    assert payload["maxLoops"] == 3
    edges = {(e["from"], e["to"]): e.get("when", "") for e in payload["edges"]}
    assert 'contains(upstream.review, "结论：不通过")' in edges[("review", "write")]
    assert "visits.review < 3" in edges[("review", "write")]
    assert "visits.review >= 3" in edges[("review", "finalize")]


def test_review_pass_first_time_goes_straight_to_finalize() -> None:
    """审校第一次就通过：只写一次初稿，直接定稿再排版。"""
    state, ops = _run(["结论：通过"])
    assert ops.ran == ["write", "review", "finalize", "format"]
    assert state["upstream"]["review"] == "结论：通过"
    assert state["upstream"]["final_story"].endswith("最终定稿正文")
    assert state["upstream"]["markdown"].endswith("最终 Markdown")


def test_review_fail_sends_draft_back_with_comments_then_passes() -> None:
    """不通过 → 带着审校意见回到写作重写；第二次通过后定稿并排版。"""
    state, ops = _run(
        [
            "结论：不通过\n1. 第二段人物动机不足，补一段心理描写。",
            "结论：通过",
        ]
    )
    assert ops.ran == ["write", "review", "write", "review", "finalize", "format"]
    rewrite_input = next(text for node, text in ops.rendered if node == "write" and "第 1 版初稿" in text)
    assert "结论：不通过" in rewrite_input
    assert "人物动机不足" in rewrite_input
    assert state["upstream"]["draft"].endswith("第 2 版初稿")
    assert state["upstream"]["review"] == "结论：通过"
    assert state["upstream"]["final_story"].endswith("最终定稿正文")


def test_review_loop_stops_after_three_rounds() -> None:
    """连续 3 轮不通过：第 3 轮后转定稿，不再回写（并由 maxLoops 兜底）。"""
    state, ops = _run(
        [
            "结论：不通过\n1. 第一轮问题",
            "结论：不通过\n1. 第二轮问题",
            "结论：不通过\n1. 第三轮问题",
        ]
    )
    assert ops.ran == [
        "write",
        "review",
        "write",
        "review",
        "write",
        "review",
        "finalize",
        "format",
    ]
    assert ops.ran.count("write") == 3
    assert ops.ran.count("review") == 3
    assert "结论：不通过" in state["upstream"]["review"]
    assert state["upstream"]["final_story"].endswith("最终定稿正文")
    assert state["visits"]["review"] == 3
