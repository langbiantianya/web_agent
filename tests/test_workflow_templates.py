"""常用 Agent 工作流模板（V4.16）。"""

from __future__ import annotations

from app.core.workflow_def import WorkflowDefinition
from app.core.workflow_templates import (
    TEMPLATES,
    build_template_definition,
    template_exists,
    template_options,
)


def test_template_options_are_bilingual_and_unique() -> None:
    """模板目录包含中英文展示信息，id 不重复。"""
    options = template_options()
    ids = [item["id"] for item in options]
    assert len(ids) == len(set(ids)) == len(TEMPLATES)
    for item in options:
        assert item["name"] and item["nameEn"]
        assert item["description"] and item["descriptionEn"]


def test_unknown_template_is_rejected() -> None:
    """未知模板返回 None，由保存路径翻成 400。"""
    assert template_exists("parallel_review") is True
    assert build_template_definition("does-not-exist", "a") is None


def test_every_template_is_a_valid_graph() -> None:
    """每个模板都必须通过唯一一份 WorkflowDefinition 校验。"""
    for spec in TEMPLATES:
        definition = build_template_definition(spec.id, "demo_agent")
        assert definition is not None
        model = WorkflowDefinition.model_validate(definition)
        assert model.nodes
        assert model.entry_id in {node.id for node in model.nodes}
        # needs_agent：agent 与 dispatcher 要绑 Agent；approval / interact 不调模型。
        agent_nodes = [node for node in model.nodes if node.needs_agent]
        assert agent_nodes
        assert all(node.agentCode == "demo_agent" for node in agent_nodes)


def test_parallel_template_fans_out_and_back_in() -> None:
    """并行模板用显式 parallel 节点分叉 / 汇聚，汇总节点有步骤级覆盖。"""
    definition = build_template_definition("parallel_review", "demo_agent")
    assert definition is not None
    nodes = {node["id"]: node for node in definition["nodes"]}
    assert nodes["fork"]["type"] == "parallel"
    assert nodes["join"]["type"] == "parallel"
    edges = [(edge["from"], edge["to"]) for edge in definition["edges"]]
    assert edges.count(("fork", "facts")) == 1
    assert edges.count(("fork", "risks")) == 1
    assert edges.count(("facts", "join")) == 1
    assert edges.count(("risks", "join")) == 1
    assert edges.count(("join", "synthesis")) == 1
    assert nodes["synthesis"]["agentOverrides"]["systemPrompt"]


def test_loop_template_uses_conditional_cycle_and_visits() -> None:
    """循环修订模板：回边带 when + visits 计数，退出边是它的反面。"""
    definition = build_template_definition("loop_until_pass", "demo_agent")
    assert definition is not None
    model = WorkflowDefinition.model_validate(definition)
    back = next(
        edge for edge in model.edges if edge.from_ == "review" and edge.to == "draft"
    )
    exit_edge = next(
        edge
        for edge in model.edges
        if edge.from_ == "review" and edge.to == "finalize"
    )
    assert "visits.review < 3" in back.when
    assert "visits.review >= 3" in exit_edge.when
    assert model.maxLoops == 3


def test_approval_template_contains_human_gate() -> None:
    """人工审批模板必须真的包含 approval 节点，而不是只写一个名字。"""
    definition = build_template_definition("approval_flow", "demo_agent")
    assert definition is not None
    approvals = [node for node in definition["nodes"] if node["type"] == "approval"]
    assert len(approvals) == 1
    assert approvals[0]["prompt"]


def test_interact_router_template_uses_interact_and_dispatcher() -> None:
    """V4.33 模板：交互节点问用户，调度智能体按回答分流到两个终端节点。"""
    definition = build_template_definition("interact_router", "demo_agent")
    assert definition is not None
    nodes = {node["id"]: node for node in definition["nodes"]}
    assert nodes["ask"]["type"] == "interact"
    assert [o["value"] for o in nodes["ask"]["options"]] == ["story", "plan"]
    assert nodes["dispatch"]["type"] == "dispatcher"
    assert nodes["dispatch"]["agentCode"] == "demo_agent"
    assert nodes["story"]["agentOverrides"]["systemPromptMode"] == "replace"
    assert nodes["plan"]["agentOverrides"]["systemPromptMode"] == "replace"
