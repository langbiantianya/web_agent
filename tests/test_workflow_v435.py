"""V4.35：调度节点（dispatcher）的候选名单更好选。

V4.33 已经能让调度节点「在下游多个节点里选一个」：出边就是候选名单，模型输出
``{"next": "<候选 id>"}``，图按它走。V4.35 补的是**让模型选得准**的那一半：

1. 每个候选后面多带一句「它负责：…」——取自候选节点的 prompt 首个有效行
   （去掉标题井号 / 列表符号、压平成一行、超长截断）。候选一多、展示名一含糊，
   只有 id + 展示名时模型很容易派错活；
2. 指令措辞明确「从下面这些候选里选**一个**，或 END 结束」。

只测纯函数（``_dispatch_instruction`` / ``_candidate_hint`` /
``with_dispatcher_overrides``）：图的执行路径（按 next 选一站、不在名单里报错）
由 ``tests/test_workflow_v433.py`` 的 dispatcher 用例覆盖。
"""

from __future__ import annotations

from types import SimpleNamespace

from app.core.run_graph import _candidate_hint, _dispatch_instruction, with_dispatcher_overrides
from app.core.workflow_def import WorkflowDefinition, WorkflowNode, collect_graph_issues


def _payload() -> dict:
    """一个调度节点 + 三个下游候选（写作 / 审校 / 排版），选完回调度。"""
    return {
        "entry": "dispatch",
        "nodes": [
            {
                "id": "dispatch",
                "type": "dispatcher",
                "label": "总调度",
                "agentCode": "boss",
                "prompt": "定稿才交给 format",
            },
            {
                "id": "write",
                "label": "写作",
                "agentCode": "a1",
                "prompt": "\n## 起草初稿\n把设定写成正文。",
            },
            {
                "id": "review",
                "label": "审校",
                "agentCode": "a2",
                "prompt": "审校并给出「结论：通过 / 不通过」",
            },
            # 没写 prompt 的候选：照样在名单里，只是没有「它负责」那一行。
            {"id": "format", "label": "排版", "agentCode": "a3"},
        ],
        "edges": [
            {"from": "dispatch", "to": "write"},
            {"from": "dispatch", "to": "review"},
            {"from": "dispatch", "to": "format"},
            {"from": "write", "to": "dispatch"},
            {"from": "review", "to": "dispatch"},
            {"from": "format", "to": "dispatch"},
        ],
    }


def _definition() -> WorkflowDefinition:
    """把 :func:`_payload` 变成已校验的定义。"""
    return WorkflowDefinition.model_validate(_payload())


def test_three_candidate_dispatcher_is_a_valid_definition():
    """三个候选 + 回到调度节点的环：调度节点是回路控制节点，配置期放行。"""
    assert collect_graph_issues(_payload()) == []


def test_dispatch_instruction_lists_every_candidate_with_its_job():
    """每个候选行后面要带「它负责：…」，模型才能凭职责而不是光凭名字挑人。"""
    definition = _definition()
    node = definition.node_by_id("dispatch")
    text = _dispatch_instruction(node, definition, ["write", "review", "format"])

    assert "- write（写作）：智能体节点" in text
    assert "- review（审校）：智能体节点" in text
    assert "- format（排版）：智能体节点" in text
    # 候选取 prompt 的首个有效行：空行跳过、井号标题去掉
    assert "它负责：起草初稿" in text
    assert "它负责：审校并给出「结论：通过 / 不通过」" in text
    # 没写 prompt 的候选没有「它负责」行（不是一段空白占位）
    assert text.count("它负责：") == 2
    # 措辞说清是「从候选里选一个」
    assert "选**一个**" in text
    # 调度节点自己的 prompt 仍然是「调度说明」，不是候选说明
    assert "调度说明：定稿才交给 format" in text


def test_candidate_hint_flattens_and_truncates():
    """超长 prompt 只取一行、截断到上限，列表符号也去掉。"""
    long_line = "- " + "把设定写成正文并且保持人物一致。" * 12
    node = WorkflowNode(id="x", label="X", agentCode="a", prompt=long_line)
    hint = _candidate_hint(node)
    assert hint.startswith("把设定写成正文")
    assert "\n" not in hint
    assert hint.endswith("…")
    assert len(hint) == 60


def test_candidate_hint_is_empty_without_prompt():
    """没写 prompt、也没有 Agent description 时没有可摘的说明。"""
    assert _candidate_hint(WorkflowNode(id="x", label="X", agentCode="a")) == ""
    assert _candidate_hint(WorkflowNode(id="y", label="Y", agentCode="a", prompt="  \n\n")) == ""


def test_candidate_hint_falls_back_to_agent_description():
    """agent 型候选的节点 prompt 通常为空：退到 Agent 行的 description。"""
    definition = _definition()
    agent = SimpleNamespace(description="依据已确认的设定写出完整的短篇小说初稿。")
    # 节点自己写了 prompt：优先用它，不看 Agent
    assert _candidate_hint(definition.node_by_id("write"), agent) == "起草初稿"
    # 节点没写 prompt（format）→ 退到 Agent 的 description
    bare = definition.node_by_id("format")
    assert _candidate_hint(bare, agent) == "依据已确认的设定写出完整的短篇小说初稿。"
    # 两边都没有 → 空串；Agent 行缺 description 属性（老替身 / 未加载）也不炸
    assert _candidate_hint(bare, SimpleNamespace(description="")) == ""
    assert _candidate_hint(bare, SimpleNamespace()) == ""
    assert _candidate_hint(bare, None) == ""


def test_dispatch_instruction_uses_agent_description_when_node_has_no_prompt():
    """传了 agents 时，没写 prompt 的候选靠 Agent description 补上「它负责」。"""
    definition = _definition()
    node = definition.node_by_id("dispatch")
    agents = {
        "a3": SimpleNamespace(description="调用排版技能把审校定稿排版成规范的 Markdown 文件。"),
    }
    text = _dispatch_instruction(node, definition, ["write", "review", "format"], agents)
    assert "它负责：调用排版技能把审校定稿排版成规范的 Markdown 文件。" in text
    # 另外两个候选仍用节点自己的 prompt
    assert "它负责：起草初稿" in text
    assert text.count("它负责：") == 3


def test_dispatcher_overrides_keep_candidate_hints_and_enum():
    """合成覆盖：enum 列出全部候选，系统指令里带上「它负责」与调度说明。"""
    definition = _definition()
    node = definition.node_by_id("dispatch")
    effective = with_dispatcher_overrides(node, definition)
    overrides = effective.agentOverrides
    assert overrides is not None
    assert overrides.responseSchema["properties"]["next"]["enum"] == [
        "write", "review", "format", "END",
    ]
    prompt = overrides.systemPrompt
    assert "它负责：起草初稿" in prompt
    assert "它负责：审校并给出「结论：通过 / 不通过」" in prompt
    assert "调度说明：定稿才交给 format" in prompt
