"""Agent 运行时组合规则与渐进技能披露（V4.15）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.agent_runtime import (
    SKILL_MODE_PROGRESSIVE,
    apply_agent_overrides,
    effective_tool_names,
)
from app.core.skill_context import (
    SkillPrompt,
    build_skill_messages,
    reset_current_skill_codes,
    set_current_skill_codes,
)
from app.core.workflow_def import AgentOverrides, WorkflowDefinition, WorkflowNode


def _skill(code: str, body: str, description: str = "desc") -> SkillPrompt:
    """造一条测试技能。"""
    return SkillPrompt(
        code=code, name=f"{code}-name", version=1, body=body, description=description
    )


def test_progressive_skill_catalog_omits_body() -> None:
    """渐进披露只给目录，不把整篇 SKILL.md 塞进上下文。"""
    plan = build_skill_messages(
        [_skill("fin", "SECRET BODY"), _skill("web", "ANOTHER BODY", "查资料")],
        budget=4000,
        max_count=5,
        mode="progressive",
    )
    assert len(plan.messages) == 1
    content = plan.messages[0]["content"]
    assert "fin" in content and "desc" in content
    assert "SECRET BODY" not in content
    assert "skill_read" in content
    assert plan.codes == ["fin", "web"]


def test_progressive_skill_budget_skips_whole_entry() -> None:
    """目录项超预算时整条跳过，并记录原因。"""
    plan = build_skill_messages(
        [_skill("ok", "", "短"), _skill("too-long", "", "超长" * 200)],
        budget=250,
        max_count=5,
        mode="progressive",
    )
    assert plan.codes == ["ok"]
    assert plan.skipped and plan.skipped[0][0] == "too-long"


def test_progressive_mode_auto_exposes_skill_read() -> None:
    """渐进披露下 skill_read 自动进工具表，且仍受技能白名单约束。"""
    agent = SimpleNamespace(
        tools=None,
        tool_policy=None,
        skill_mode=SKILL_MODE_PROGRESSIVE,
    )
    token = set_current_skill_codes({"fin"})
    try:
        assert effective_tool_names(agent) == ["skill_read"]
    finally:
        reset_current_skill_codes(token)
    # 没有已授权技能时不能凭空白送工具。
    token = set_current_skill_codes(set())
    try:
        assert effective_tool_names(agent) is None
    finally:
        reset_current_skill_codes(token)


def test_agent_overrides_merge_without_mutating_base() -> None:
    """节点覆盖只改拷贝：append 提示词、显式空数组清空能力、保留其余配置。"""
    base = SimpleNamespace(
        system_prompt="基础角色",
        model="base-model",
        temperature=0.7,
        max_tokens=2048,
        tools=["calc"],
        skills=["a"],
        skill_mode="eager",
        max_tool_rounds=5,
        response_format="text",
        response_schema=None,
    )
    overrides = AgentOverrides(
        systemPrompt="本步骤只做核对",
        temperature=0.2,
        maxTokens=512,
        tools=[],
        skills=["b"],
        skillMode="progressive",
        maxToolRounds=3,
    )
    merged = apply_agent_overrides(base, overrides)
    assert base.system_prompt == "基础角色"
    assert base.tools == ["calc"]
    assert merged.system_prompt == "基础角色\n\n本步骤只做核对"
    assert merged.temperature == 0.2
    assert merged.max_tokens == 512
    assert merged.tools == []
    assert merged.skills == ["b"]
    assert merged.skill_mode == "progressive"
    assert merged.max_tool_rounds == 3
    # 未覆盖的字段继承。
    assert merged.model == "base-model"


def test_agent_overrides_replace_prompt_mode() -> None:
    """replace 模式整段替换 system prompt。"""
    base = SimpleNamespace(system_prompt="旧角色")
    merged = apply_agent_overrides(
        base, AgentOverrides(systemPrompt="新角色", systemPromptMode="replace")
    )
    assert merged.system_prompt == "新角色"
    assert base.system_prompt == "旧角色"


def test_workflow_node_accepts_agent_overrides() -> None:
    """agent 节点可带覆盖位，并且可以正常序列化。"""
    definition = WorkflowDefinition.model_validate(
        {
            "entry": "n1",
            "nodes": [
                {
                    "id": "n1",
                    "agentCode": "a",
                    "agentOverrides": {
                        "systemPrompt": "额外约束",
                        "temperature": 0.1,
                    },
                }
            ],
            "edges": [],
            "inputTemplate": "{{user_input}}",
        }
    )
    node = definition.nodes[0]
    assert node.agentOverrides is not None
    assert node.agentOverrides.systemPrompt == "额外约束"
    assert node.agentOverrides.temperature == 0.1
    dumped = definition.model_dump(by_alias=True, exclude_none=True)
    assert dumped["nodes"][0]["agentOverrides"]["temperature"] == 0.1


def test_agent_overrides_rejects_invalid_response_schema() -> None:
    """节点级 responseSchema 与 Agent 级共用同一份 Schema 语法校验。"""
    with pytest.raises(ValidationError):
        AgentOverrides(responseSchema={"type": "not-a-json-type"})


def test_approval_node_rejects_agent_overrides() -> None:
    """审批节点不调模型，带 agentOverrides 是配置错误。"""
    with pytest.raises(ValidationError):
        WorkflowNode(
            id="ok",
            type="approval",
            prompt="请确认",
            agentOverrides=AgentOverrides(temperature=0.1),
        )


def test_workflow_validation_locates_nested_override_field() -> None:
    """嵌套覆盖的校验错误带完整字段路径，前端能定位到具体项。"""
    from services.admin_web.workflow_validation import _definition_errors

    errors = _definition_errors(
        {
            "entry": "n1",
            "nodes": [
                {
                    "id": "n1",
                    "agentCode": "a",
                    "agentOverrides": {"temperature": 9},
                }
            ],
            "edges": [],
            "inputTemplate": "{{user_input}}",
        }
    )
    assert any(e.get("field") == "n1.agentOverrides.temperature" for e in errors)


async def test_override_validation_rejects_unknown_tools_and_skills(db) -> None:
    """节点覆盖里的工具/技能引用在保存期就要查库校验。"""
    from services.admin_web.agent_override_validation import override_errors

    definition = {
        "nodes": [
            {
                "id": "n1",
                "agentCode": "a",
                "agentOverrides": {
                    "tools": ["definitely-not-a-tool"],
                    "skills": ["definitely-not-a-skill"],
                },
            }
        ]
    }
    errors = await override_errors(db, definition, "default")
    assert {e["field"] for e in errors} == {
        "agentOverrides.tools",
        "agentOverrides.skills",
    }
