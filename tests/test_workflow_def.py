"""Workflow definition 解析与校验（设计文档 §4.2 / §6.1）。"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.core.workflow_def import (
    WorkflowDefinition,
    WorkflowNode,
    collect_graph_issues,
    render_template,
)

LINEAR = {
    "entry": "planner",
    "nodes": [
        {"id": "planner", "agentCode": "planner", "outputKey": "plan"},
        {"id": "researcher", "agentCode": "researcher", "outputKey": "facts"},
        {"id": "writer", "agentCode": "writer", "outputKey": "answer"},
    ],
    "edges": [
        {"from": "planner", "to": "researcher"},
        {"from": "researcher", "to": "writer"},
    ],
    "inputTemplate": "问题：{{user_input}}\n上游：{{upstream}}",
}


def test_topo_order_follows_edges():
    """执行顺序必须由 edges 拓扑推出，不能偷懒用 nodes 的声明顺序。

    用户在配置里把节点乱序排列时，编排必须照 edges 走，否则「谁先跑」全看运气。
    """
    d = WorkflowDefinition.model_validate(LINEAR)
    assert [n.id for n in d.topo_order()] == ["planner", "researcher", "writer"]


def test_edges_may_be_omitted_for_single_node_pipeline():
    """单节点流水线没有 edges 也很常见，不能因此报「缺边」而配不出来。"""
    d = WorkflowDefinition.model_validate(
        {"nodes": [{"id": "solo", "agentCode": "solo"}]}
    )
    assert [n.id for n in d.topo_order()] == ["solo"]


def test_definition_uses_from_alias():
    """``from`` 是 Python 关键字，边模型必须用 ``from_`` 别名并正确映射。

    忘了 alias 会让合法的边定义直接校验失败。
    """
    d = WorkflowDefinition.model_validate(LINEAR)
    assert d.edges[0].from_ == "planner"


def test_unknown_entry_rejected():
    """entry 指向不存在的节点：配置期就拒，否则运行期找不到起点。"""
    bad = {**LINEAR, "entry": "nope"}
    with pytest.raises(ValueError, match="entry 节点不存在"):
        WorkflowDefinition.model_validate(bad)


def test_edge_to_unknown_node_rejected():
    """悬空的边（to 指向幽灵节点）必须拒：拓扑排序会漏掉这个节点。"""
    bad = {**LINEAR, "edges": [{"from": "planner", "to": "ghost"}]}
    with pytest.raises(ValueError, match="不存在的节点"):
        WorkflowDefinition.model_validate(bad)


def test_cycle_rejected():
    """环状定义会让拓扑排序死循环，必须在配置期就报错而不是运行期卡死。"""
    bad = {
        "entry": "a",
        "nodes": [
            {"id": "a", "agentCode": "a"},
            {"id": "b", "agentCode": "b"},
        ],
        "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
    }
    with pytest.raises(ValueError, match="环"):
        WorkflowDefinition.model_validate(bad)


def test_duplicate_node_id_rejected():
    """节点 id 重复会让 ``by_id`` 静默覆盖一个节点，编排时少跑一个 Agent。"""
    bad = {
        "nodes": [{"id": "a", "agentCode": "x"}, {"id": "a", "agentCode": "y"}]
    }
    with pytest.raises(ValueError, match="节点 id 重复"):
        WorkflowDefinition.model_validate(bad)


DAG = {
    "entry": "root",
    "nodes": [
        {"id": "root", "agentCode": "root", "outputKey": "plan"},
        {"id": "left", "agentCode": "left", "outputKey": "left_out"},
        {"id": "right", "agentCode": "right", "outputKey": "right_out"},
        {"id": "join", "agentCode": "join"},
    ],
    "edges": [
        {"from": "root", "to": "left"},
        {"from": "root", "to": "right"},
        {"from": "left", "to": "join"},
        {"from": "right", "to": "join"},
    ],
}


def test_branching_dag_accepted_from_v3():
    """V3 起 DAG 合法：分叉 + 汇聚都要在配置期放行。"""
    d = WorkflowDefinition.model_validate(DAG)
    assert {n.id for n in d.topo_order()} == {"root", "left", "right", "join"}
    # 分叉后两个分支应当落在同一层（并行），而不是被排成一前一后
    order = [n.id for n in d.topo_order()]
    assert order.index("join") == 3


def test_cycle_still_rejected():
    """环必须继续拒绝——它让执行顺序无法确定，而且会触发 recursion_limit。"""
    cyc = {
        "entry": "a",
        "nodes": [{"id": x, "agentCode": x} for x in ("a", "b")],
        "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
    }
    with pytest.raises(ValueError, match="环"):
        WorkflowDefinition.model_validate(cyc)


def test_orphan_node_rejected():
    """从 entry 走不到的节点是死配置：保存不报错，但它永远不会跑。"""
    orphan = {
        "entry": "a",
        "nodes": [{"id": "a", "agentCode": "a"}, {"id": "lost", "agentCode": "x"}],
        "edges": [],
    }
    with pytest.raises(ValueError, match="孤立节点"):
        WorkflowDefinition.model_validate(orphan)


def test_conditional_edge_syntax_checked_at_config_time():
    """条件表达式拼错必须在保存时就被拒，而不是跑到那个分支才炸。"""
    bad = {
        "entry": "a",
        "nodes": [{"id": "a", "agentCode": "a"}, {"id": "b", "agentCode": "b"}],
        "edges": [{"from": "a", "to": "b", "when": 'contains(upstream.a, "x"'}],
    }
    with pytest.raises(ValueError, match="语法错误"):
        WorkflowDefinition.model_validate(bad)


def test_conditional_edge_unknown_output_key_rejected():
    """引用不存在的 outputKey 会被拒：否则运行期只会安静地走错分支。"""
    bad = {
        "entry": "a",
        "nodes": [
            {"id": "a", "agentCode": "a", "outputKey": "plan"},
            {"id": "b", "agentCode": "b"},
            {"id": "c", "agentCode": "c"},
        ],
        "edges": [
            {"from": "a", "to": "b", "when": 'contains(upstream.plna, "x")'},
            {"from": "a", "to": "c", "when": "true"},
        ],
    }
    with pytest.raises(ValueError, match="upstream.plna"):
        WorkflowDefinition.model_validate(bad)


def test_mixed_conditional_and_unconditional_outgoing_rejected():
    """同一节点出边混用条件与无条件时语义不明确，明确拒掉。"""
    mixed = {
        "entry": "a",
        "nodes": [
            {"id": "a", "agentCode": "a", "outputKey": "out"},
            {"id": "b", "agentCode": "b"},
            {"id": "c", "agentCode": "c"},
        ],
        "edges": [
            {"from": "a", "to": "b"},
            {"from": "a", "to": "c", "when": 'contains(upstream.out, "x")'},
        ],
    }
    with pytest.raises(ValueError, match="混用"):
        WorkflowDefinition.model_validate(mixed)


def test_conditional_fanin_rejected():
    """条件边做汇聚输入会被拒：条件不成立时 LangGraph 会永远等不到汇聚节点。

    夹具刻意让 root 的出边**全是无条件**（并行分叉），这样触发的才是汇聚规则
    而不是「出边混用」规则——两个校验的优先级要能被分别测到。
    """
    fanin = {
        "entry": "root",
        "nodes": [
            {"id": "root", "agentCode": "root", "outputKey": "plan"},
            {"id": "left", "agentCode": "left", "outputKey": "left_out"},
            {"id": "right", "agentCode": "right", "outputKey": "right_out"},
            {"id": "join", "agentCode": "join"},
        ],
        "edges": [
            {"from": "root", "to": "left"},
            {"from": "root", "to": "right"},
            {"from": "left", "to": "join", "when": 'is_empty(upstream.left_out)'},
            {"from": "right", "to": "join"},
        ],
    }
    with pytest.raises(ValueError, match="汇聚节点"):
        WorkflowDefinition.model_validate(fanin)


def test_all_conditional_fanin_rejected():
    """全部入边都是条件边的汇聚同样拒绝，并给出可执行的改法。"""
    fanin = {
        "entry": "root",
        "nodes": [
            {"id": "root", "agentCode": "root", "outputKey": "plan"},
            {"id": "left", "agentCode": "left"},
            {"id": "right", "agentCode": "right"},
            {"id": "join", "agentCode": "join"},
        ],
        "edges": [
            {"from": "root", "to": "left", "when": "true"},
            {"from": "root", "to": "right", "when": "true"},
            {"from": "left", "to": "join", "when": "true"},
            {"from": "right", "to": "join", "when": "true"},
        ],
    }
    with pytest.raises(ValueError, match="全是条件边"):
        WorkflowDefinition.model_validate(fanin)


def test_conditional_branch_accepted():
    """标准的「二选一」分支要能配出来。"""
    branch = {
        "entry": "root",
        "nodes": [
            {"id": "root", "agentCode": "root", "outputKey": "plan"},
            {"id": "deep", "agentCode": "deep"},
            {"id": "shallow", "agentCode": "shallow"},
        ],
        "edges": [
            {"from": "root", "to": "deep", "when": 'contains(upstream.plan, "深入")'},
            {"from": "root", "to": "shallow", "when": "true"},
        ],
    }
    d = WorkflowDefinition.model_validate(branch)
    assert len(d.edges) == 2
    assert sum(1 for e in d.edges if e.when) == 2


def test_render_input_substitutes_user_and_upstream():
    """模板变量要同时填上「用户问题」和「上游产出」，这是节点间唯一的数据通道。"""
    d = WorkflowDefinition.model_validate(LINEAR)
    out = d.render_input("怎么接入？", {"plan": "第一步…"})
    assert "怎么接入？" in out
    assert "plan" in out and "第一步…" in out


def test_render_input_handles_empty_upstream():
    """首个节点没有上游时要给占位文本，不能把裸 ``{{upstream}}`` 发给模型。"""
    d = WorkflowDefinition.model_validate(LINEAR)
    assert "（无）" in d.render_input("问题", {})


def test_render_template_leaves_unknown_vars():
    """未知变量保持原样而不是清空或抛错：模板里出现未赋值占位符不该让整条 run 失败。"""
    assert render_template("a={{x}} b={{y}}", {"x": "1"}) == "a=1 b={{y}}"


def test_template_vars_extraction():
    """能扫出模板用到的变量，配置页才能在保存前提示「这个变量没人喂」。"""
    d = WorkflowDefinition.model_validate(LINEAR)
    assert {"user_input", "upstream"} <= d.template_vars()


# ------------------------------------------------- inputTemplate 的变量校验（V3）


def test_render_input_substitutes_each_output_key():
    """``{{outputKey}}`` 必须逐个替换——这是 DAG 下把两条分支分开传给汇聚节点的方式。

    曾经只替换 ``{{user_input}}`` 和 ``{{upstream}}`` 两个固定串，docstring 承诺的
    逐键引用其实没实现：模板里写 ``{{left_out}}`` 会原样发给模型看。
    """
    d = WorkflowDefinition.model_validate({
        **LINEAR,
        "inputTemplate": "问：{{user_input}}\n计划：{{plan}}\n事实：{{facts}}\n全：{{upstream}}",
    })
    out = d.render_input("问题", {"plan": "左产", "facts": "右产"})
    assert "计划：左产" in out and "事实：右产" in out
    assert "{{" not in out, f"有占位符没渲染：{out}"


def test_unknown_template_var_rejected_at_config_time():
    """模板变量拼错要在保存时拦下。

    运行期对未知变量是「原样保留」（一次拼错不该让整条 run 失败），但代价是
    ``{{拼错}}`` 会原封不动出现在 prompt 里，看起来像模型在胡说。配置期拦掉
    成本最低：用户改个字段名就行。
    """
    bad = {**LINEAR, "inputTemplate": "{{user_input}} {{plat}}"}
    with pytest.raises(ValueError, match="未知变量"):
        WorkflowDefinition.model_validate(bad)


def test_bare_dotted_template_var_gets_upstream_prefix_hint():
    """``{{plan.score}}`` 要提示改成带 upstream. 前缀的写法。"""
    bad = {**LINEAR, "inputTemplate": "{{user_input}} {{plan.score}}"}
    with pytest.raises(ValueError, match="upstream.plan.score"):
        WorkflowDefinition.model_validate(bad)


def test_upstream_json_paths_are_accepted_at_config_time():
    """``upstream.<outputKey>.<field>`` 与普通输出键一样参与保存期校验。"""
    ok = {
        **LINEAR,
        "inputTemplate": (
            "{{user_input}} {{upstream.plan}} "
            "{{upstream.facts.0.title}} {{upstream.answer.verdict}}"
        ),
    }
    definition = WorkflowDefinition.model_validate(ok)
    assert {
        "user_input",
        "upstream.plan",
        "upstream.facts.0.title",
        "upstream.answer.verdict",
    } <= definition.template_vars()


def test_unknown_output_key_in_structured_path_is_rejected():
    """JSON 路径的第一段仍必须是本图已声明的 outputKey。"""
    bad = {**LINEAR, "inputTemplate": "{{upstream.missing.score}}"}
    with pytest.raises(ValueError, match="未知变量"):
        WorkflowDefinition.model_validate(bad)


def test_render_structured_upstream_fields_and_nested_values():
    """对象、数组下标与 JSON 字面量都能渲染成下游 prompt 文本。"""
    definition = WorkflowDefinition.model_validate({
        **LINEAR,
        "inputTemplate": (
            "得分={{upstream.plan.score}} "
            "名称={{upstream.plan.items.0.name}} "
            "开关={{upstream.plan.ok}} "
            "原文={{upstream.plan}}"
        ),
    })
    raw = '{"score": 7}'
    out = definition.render_input(
        "问题",
        {"plan": raw},
        {
            "plan": {
                "score": 7,
                "items": [{"name": "甲"}],
                "ok": True,
            }
        },
    )
    assert "得分=7" in out
    assert "名称=甲" in out
    assert "开关=true" in out
    assert f"原文={raw}" in out
    assert "{{" not in out


def test_render_missing_structured_field_keeps_placeholder():
    """字段缺失时保留占位符，避免拼错的路径被静默抹空。"""
    definition = WorkflowDefinition.model_validate({
        **LINEAR,
        "inputTemplate": "值={{upstream.plan.missing}}",
    })
    out = definition.render_input("问题", {"plan": "纯文本"}, {})
    assert out == "值={{upstream.plan.missing}}"


def test_upstream_dotted_without_field_returns_raw_text():
    """``{{upstream.plan}}`` 是原始文本别名，不会把整个对象 repr 出来。"""
    definition = WorkflowDefinition.model_validate({
        **LINEAR,
        "inputTemplate": "{{upstream.plan}}",
    })
    assert definition.render_input("问题", {"plan": "原始文本"}, {}) == "原始文本"


def test_template_var_may_be_any_node_output_key():
    """outputKey 是合法模板变量——哪怕它由本图后面的节点产出。

    静态校验只认「这张图里存在哪些 outputKey」，不判断拓扑先后：用户完全可能
    先配好下游再配上游的产出键，没必要拦。
    """
    ok = {**LINEAR, "inputTemplate": "{{user_input}} {{answer}}"}
    assert WorkflowDefinition.model_validate(ok).template_vars() == {"user_input", "answer"}


def test_bare_output_key_in_when_rejected():
    """``when`` 里的裸 outputKey 必须拒绝并提示加 ``upstream.`` 前缀。

    求值期的 scope 只有 ``upstream`` 与 ``user_input`` 两个根，裸名会静默求值成
    None → 条件恒假 → 走错分支，而且**没有任何报错**。这是本轮端到端实测踩到的。
    """
    bad = {
        "entry": "root",
        "nodes": [
            {"id": "root", "agentCode": "a1", "outputKey": "plan"},
            {"id": "deep", "agentCode": "a2", "outputKey": "deep_out"},
            {"id": "shallow", "agentCode": "a3", "outputKey": "shallow_out"},
        ],
        "edges": [
            {"from": "root", "to": "deep", "when": 'plan == "深入"'},
            {"from": "root", "to": "shallow", "when": "true"},
        ],
    }
    with pytest.raises(ValueError, match="upstream.plan"):
        WorkflowDefinition.model_validate(bad)


def test_user_input_allowed_as_bare_name_in_when():
    """``user_input`` 是 scope 的根之一，裸写是合法的，不能被上面的规则误伤。"""
    ok = {
        "entry": "root",
        "nodes": [
            {"id": "root", "agentCode": "a1", "outputKey": "plan"},
            {"id": "a", "agentCode": "a2"},
            {"id": "b", "agentCode": "a3"},
        ],
        "edges": [
            {"from": "root", "to": "a", "when": 'contains(user_input, "深入")'},
            {"from": "root", "to": "b", "when": "true"},
        ],
    }
    assert len(WorkflowDefinition.model_validate(ok).edges) == 2


def test_workflow_node_accepts_optional_label():
    """节点可带展示用 label，且缺省时为空串。"""
    node = WorkflowNode(id="step1", type="agent", agentCode="planner")
    assert node.label == ""
    assert WorkflowNode(id="s", type="agent", agentCode="p", label="意图识别").label == (
        "意图识别"
    )
    # label 的全部价值在画布上区分节点，所以它必须能穿过真实落库路径
    # （app/api/routes/workflow.py 用 model_dump(by_alias=True, exclude_none=True) 存库）。
    definition = WorkflowDefinition.model_validate(
        {
            "entry": "s",
            "nodes": [
                {"id": "s", "type": "agent", "agentCode": "p", "label": "意图识别"}
            ],
            "edges": [],
        }
    )
    dumped = definition.model_dump(by_alias=True, exclude_none=True)
    assert dumped["nodes"][0]["label"] == "意图识别"
    # label 上限 128：超长必须在配置期就被拒，不能存进去再让画布去兜。
    with pytest.raises(ValueError):
        WorkflowNode(id="s", type="agent", agentCode="p", label="x" * 129)


def test_workflow_definition_keeps_top_level_layout_key():
    """definition 顶层 layout 坐标键必须原样保留，不被校验丢掉。"""
    payload = {
        "entry": "step1",
        "nodes": [{"id": "step1", "type": "agent", "agentCode": "planner"}],
        "edges": [],
        "layout": {
            "nodes": {"step1": {"x": 80, "y": 120}},
            "viewport": {"x": 0, "y": 0, "scale": 1},
        },
    }
    definition = WorkflowDefinition.model_validate(payload)
    dumped = definition.model_dump(by_alias=True, exclude_none=True)
    assert dumped["layout"] == payload["layout"]
    # dict 相等分不出 80 与 80.0，坐标被改写成浮点会悄悄通过；再比一次 JSON 文本，
    # 把「键集合、结构、数值类型」一起锁住。
    assert json.dumps(dumped["layout"], sort_keys=True) == json.dumps(
        payload["layout"], sort_keys=True
    )


# ------------------------------------------------- 结构化图校验（V4.8）


def test_collect_graph_issues_reports_all_problems_with_targets():
    """一次收集全部问题，并给每条问题标出节点或边。"""
    payload = {
        "entry": "step1",
        "nodes": [
            {"id": "step1", "type": "agent", "agentCode": "planner"},
            {"id": "review", "type": "agent", "agentCode": "writer"},
            {"id": "lonely", "type": "agent", "agentCode": "writer"},
        ],
        "edges": [
            {"from": "step1", "to": "review", "when": "upstream.nope == \"x\""},
        ],
    }
    issues = collect_graph_issues(payload)
    messages = [issue.message for issue in issues]
    assert any("lonely" in m for m in messages)
    assert any("upstream.nope" in m for m in messages)
    orphan = next(i for i in issues if "lonely" in i.message)
    assert "lonely" in orphan.node_ids
    bad_edge = next(i for i in issues if "upstream.nope" in i.message)
    assert "step1->review" in bad_edge.edge_refs


def test_collect_graph_issues_is_empty_for_valid_graph():
    """合法图没有 issue。"""
    payload = {
        "entry": "a",
        "nodes": [
            {"id": "a", "type": "agent", "agentCode": "planner"},
            {"id": "b", "type": "agent", "agentCode": "writer"},
        ],
        "edges": [{"from": "a", "to": "b"}],
    }
    assert collect_graph_issues(payload) == []


def test_validate_graph_message_unchanged_after_refactor():
    """改造后 WorkflowDefinition 抛出的消息与既有断言逐字一致。"""
    payload = {
        "entry": "a",
        "nodes": [
            {"id": "a", "type": "agent", "agentCode": "planner"},
            {"id": "b", "type": "agent", "agentCode": "writer"},
        ],
        "edges": [{"from": "a", "to": "b", "when": "upstream.missing == \"x\""}],
    }
    with pytest.raises(ValidationError) as excinfo:
        WorkflowDefinition.model_validate(payload)
    text = str(excinfo.value)
    assert "upstream.missing" in text
    assert "不存在" in text


# ------------------------------------------------- 畸形负载的防御（V4.8）


def test_collect_graph_issues_survives_malformed_payload():
    """畸形负载不能把规则层变成 500：形状问题要报成 issue，而不是抛异常。

    ``collect_graph_issues`` 是校验端点唯一的规则来源，输入是任意客户端
    JSON。``nodes`` / ``edges`` 不一定是数组，元素不一定是对象——这些都必须
    被安全地报出来。
    """
    cases = [
        {"nodes": ["x"], "edges": []},
        {"nodes": [None], "edges": []},
        {"nodes": [{"id": "a"}], "edges": ["x"]},
        {"nodes": {}, "edges": []},
        {"nodes": [], "edges": {}},
        {"nodes": "abc", "edges": []},
        {"nodes": [{"id": "a"}], "edges": [None]},
    ]
    for payload in cases:
        issues = collect_graph_issues(payload)
        assert issues, f"畸形负载应产出 issue：{payload}"
        assert all(i.message for i in issues), f"issue 必须带文案：{payload}"


def test_collect_graph_issues_reports_shape_problems_instead_of_skipping():
    """畸形部分要**报出来**——静默跳过会让畸形节点从错误列表里消失。

    用户以为图是干净的，保存下去才在别处炸——那正是这层要避免的。
    """
    issues = collect_graph_issues({"nodes": ["x", None], "edges": []})
    messages = [i.message for i in issues]
    assert any("nodes[0]" in m for m in messages)
    assert any("nodes[1]" in m for m in messages)

    issues = collect_graph_issues({"nodes": [{"id": "a"}], "edges": ["x"]})
    assert any("edges[0]" in m for m in messages + [i.message for i in issues])

    issues = collect_graph_issues({"nodes": {}, "edges": []})
    assert [i.message for i in issues] == ["nodes 必须是数组"]

    issues = collect_graph_issues({"nodes": [], "edges": {}})
    assert [i.message for i in issues] == ["edges 必须是数组"]


def test_collect_graph_issues_rejects_nodes_without_valid_id():
    """没有合法字符串 id 的节点不能被当成 id="None"。

    否则两个都缺 id 的节点会互相顶替，图结构被算错；而在模型路径上 pydantic
    本就会拦下这种节点（``id`` 必须是长度 ≥1 的字符串），所以这条防御在模型
    路径上是 no-op。
    """
    issues = collect_graph_issues(
        {"nodes": [{"agentCode": "x"}, {"agentCode": "y"}], "edges": []}
    )
    messages = [i.message for i in issues]
    # 两个缺 id 的节点各报一条，不合并、不顶替
    assert len(messages) == 2
    assert any("nodes[0]" in m for m in messages)
    assert any("nodes[1]" in m for m in messages)
    # 也不能被当成 id="None" 参与图结构计算
    assert not any("None" in m for m in messages)

    # 非字符串 id 同样不算合法 id
    for bad_id in (123, "", None):
        issues = collect_graph_issues({"nodes": [{"id": bad_id}], "edges": []})
        assert issues and "缺少合法 id" in issues[0].message


def test_collect_graph_issues_keeps_model_path_free_of_shape_issues():
    """模型路径上防御必须是 no-op：pydantic 保证形状合法，产出的 issue 恒为空。

    这条守住「防御不得影响既有消息」的前提：一旦模型路径上冒出形状 issue，
    ``_validate_graph`` 抛出的第一条消息就会变。
    """
    definition = WorkflowDefinition.model_validate(LINEAR)
    payload = definition.model_dump(by_alias=True, exclude_none=True)
    assert collect_graph_issues(payload) == []


# ------------------------------------------------- 边源点字段归一（from / from_）


def test_collect_graph_issues_treats_from_underscore_like_from():
    """``from_`` 作键的边必须与 ``from`` 作键产出**完全一样**的 issue 列表。

    ``WorkflowEdge`` 开了 ``populate_by_name=True``，两种键 pydantic 都收；
    图校验若只认 ``from``，就会出现「画布说非法、保存接口却放行」——
    校验端点与保存路径对同一份数据给出不同结论。
    """
    nodes = [
        {"id": "a", "type": "agent", "agentCode": "planner"},
        {"id": "b", "type": "agent", "agentCode": "writer"},
    ]
    with_alias = {"entry": "a", "nodes": nodes, "edges": [{"from": "a", "to": "b"}]}
    with_field_name = {
        "entry": "a",
        "nodes": nodes,
        "edges": [{"from_": "a", "to": "b"}],
    }
    assert collect_graph_issues(with_field_name) == collect_graph_issues(with_alias)
    assert collect_graph_issues(with_field_name) == []


def test_collect_graph_issues_reports_real_source_for_from_underscore():
    """``from_`` 作键且**真的**指向不存在的节点时，消息里要有真实源点 id。

    归一之前这里会读出空串，消息变成「edge 引用了不存在的节点： -> b」，
    用户既看不到是哪条边、也看不到源点是谁。
    """
    payload = {
        "entry": "a",
        "nodes": [
            {"id": "a", "type": "agent", "agentCode": "planner"},
            {"id": "b", "type": "agent", "agentCode": "writer"},
        ],
        "edges": [{"from_": "ghost", "to": "b"}],
    }
    messages = [issue.message for issue in collect_graph_issues(payload)]
    assert "edge 引用了不存在的节点：ghost -> b" in messages


def test_model_validate_accepts_from_underscore_key():
    """模型层要收 ``from_`` 作键的边——这是 ``populate_by_name=True`` 的既有行为。

    本次只让图校验跟上模型层，不改模型层的收键规则。
    """
    definition = WorkflowDefinition.model_validate({
        "entry": "a",
        "nodes": [
            {"id": "a", "type": "agent", "agentCode": "planner"},
            {"id": "b", "type": "agent", "agentCode": "writer"},
        ],
        "edges": [{"from_": "a", "to": "b"}],
    })
    assert definition.edges[0].from_ == "a"


def test_from_key_messages_unchanged():
    """用 ``from`` 作键的既有路径，消息必须逐字不变。

    显式钉住，防止后续改动悄悄漂移：归一只该影响 ``from_`` 作键的负载。
    """
    payload = {
        "entry": "a",
        "nodes": [
            {"id": "a", "type": "agent", "agentCode": "planner"},
            {"id": "b", "type": "agent", "agentCode": "writer"},
        ],
        "edges": [{"from": "ghost", "to": "b"}],
    }
    issues = collect_graph_issues(payload)
    assert [issue.message for issue in issues] == [
        "edge 引用了不存在的节点：ghost -> b",
        "以下节点从 entry 走不到（孤立节点）：b",
    ]
    with pytest.raises(ValidationError) as excinfo:
        WorkflowDefinition.model_validate(payload)
    assert "edge 引用了不存在的节点：ghost -> b" in str(excinfo.value)


# ------------------------------------------------- 环的定位信息（V4.8 收尾）


def test_collect_graph_issues_locates_cycle_nodes_and_edges():
    """环上的节点与边都要被指出来（设计验收 6）。

    修复前这条 issue 只有一句文案：画布拿不到 id，成环时既不会标红任何节点，
    错误条里也只能让管理员自己在一串中文里找名字。
    """
    payload = {
        "entry": "a",
        "nodes": [
            {"id": "a", "type": "agent", "agentCode": "planner"},
            {"id": "b", "type": "agent", "agentCode": "writer"},
            {"id": "c", "type": "agent", "agentCode": "writer"},
            {"id": "tail", "type": "agent", "agentCode": "writer"},
        ],
        "edges": [
            {"from": "a", "to": "b"},
            {"from": "b", "to": "c"},
            {"from": "c", "to": "a"},
            # 环的下游：它自己不在环上，不能算进 node_ids。
            {"from": "c", "to": "tail"},
        ],
    }
    issues = collect_graph_issues(payload)
    assert [i.message for i in issues] == ["definition 存在环，无法确定执行顺序"]
    cycle = issues[0]
    assert cycle.node_ids == ("a", "b", "c")
    assert "tail" not in cycle.node_ids
    assert set(cycle.edge_refs) == {"a->b", "b->c", "c->a"}


def test_collect_graph_issues_locates_self_loop():
    """自环同样是环：节点要自己被指出来，边也要。"""
    payload = {
        "entry": "a",
        "nodes": [{"id": "a", "type": "agent", "agentCode": "planner"}],
        "edges": [{"from": "a", "to": "a"}],
    }
    issues = collect_graph_issues(payload)
    assert [i.message for i in issues] == ["definition 存在环，无法确定执行顺序"]
    assert issues[0].node_ids == ("a",)
    assert issues[0].edge_refs == ("a->a",)


def test_collect_graph_issues_locates_parallel_cycles_together():
    """两个互不相连的环一起报，节点集合取并集。"""
    payload = {
        "entry": "a",
        "nodes": [{"id": i, "type": "agent", "agentCode": "x"} for i in "abcd"],
        "edges": [
            {"from": "a", "to": "b"},
            {"from": "b", "to": "a"},
            {"from": "c", "to": "d"},
            {"from": "d", "to": "c"},
        ],
    }
    issues = collect_graph_issues(payload)
    cycle = next(i for i in issues if "存在环" in i.message)
    assert cycle.node_ids == ("a", "b", "c", "d")
    assert set(cycle.edge_refs) == {"a->b", "b->a", "c->d", "d->c"}


def test_every_rule_issue_carries_location():
    """节点/边级别的每条 issue 都要带 node_ids 或 edge_refs（设计验收 12）。

    形状类（``nodes`` 不是数组…）与模板类（``inputTemplate`` 引用了未知变量）
    issue 指向的是数组位置或定义级字段，没有节点/边可指，不在本用例范围内。
    """
    nodes = [
        {"id": "a", "type": "agent", "agentCode": "planner"},
        {"id": "b", "type": "agent", "agentCode": "writer"},
        {"id": "c", "type": "agent", "agentCode": "writer"},
        {"id": "lonely", "type": "agent", "agentCode": "writer"},
    ]
    cases = {
        "孤立节点": {
            "entry": "a",
            "nodes": nodes,
            "edges": [{"from": "a", "to": "b"}],
        },
        "入边混条件边": {
            "entry": "a",
            "nodes": nodes[:3],
            "edges": [
                {"from": "a", "to": "c"},
                {"from": "b", "to": "c", "when": 'upstream.a == "x"'},
            ],
        },
        "出边混用": {
            "entry": "a",
            "nodes": nodes[:3],
            "edges": [
                {"from": "a", "to": "b", "when": 'upstream.a == "x"'},
                {"from": "a", "to": "c"},
            ],
        },
        "when 语法错误": {
            "entry": "a",
            "nodes": nodes[:2],
            "edges": [{"from": "a", "to": "b", "when": 'contains(upstream.a, "x"'}],
        },
        "when 引用未知变量": {
            "entry": "a",
            "nodes": nodes[:3],
            "edges": [
                {"from": "a", "to": "c"},
                {"from": "b", "to": "c", "when": "nope"},
            ],
        },
        "when 引用不存在的 upstream": {
            "entry": "a",
            "nodes": nodes[:2],
            "edges": [
                {"from": "a", "to": "b", "when": 'upstream.missing == "x"'},
            ],
        },
        "边指向不存在的节点": {
            "entry": "a",
            "nodes": nodes[:2],
            "edges": [{"from": "a", "to": "ghost"}],
        },
        "entry 不存在": {
            "entry": "ghost",
            "nodes": nodes[:2],
            "edges": [{"from": "a", "to": "b"}],
        },
        "成环": {
            "entry": "a",
            "nodes": nodes[:2],
            "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}],
        },
    }
    for name, payload in cases.items():
        issues = collect_graph_issues(payload)
        assert issues, f"夹具应当产出 issue：{name}"
        assert all(
            issue.node_ids or issue.edge_refs for issue in issues
        ), f"{name} 的 issue 没有定位：{[i.message for i in issues]}"
