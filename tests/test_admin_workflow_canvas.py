"""画布迁进 SvelteKit 之后的协议端点（JSON API）。

画布 DOM 与交互全部在 SvelteKit 里，Python 侧只保留两个 JSON 端点：

- ``POST /admin/api/workflows/validate``——实时校验，不写库；
- ``PUT /admin/api/workflows/{code}``——带 ``definition`` 时校验并保存整张图。

图定义的**写路径**就是第二个端点，所以它的行为必须被钉住：坐标、label、
inputTemplate 原样落库；校验不过时回 400 + 逐条错误（``ok: false``），
管理员在画布上还没保存的图不会被静默丢掉。
"""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa

from app.models.agent import Agent
from app.models.workflow import Workflow
from services.admin_web.db import AdminSessionLocal


async def _client():
    """建立带平台超级管理员会话的 ASGI 客户端。"""
    from tests.test_admin_web import _create_seeded_logged_in_super_admin

    return await _create_seeded_logged_in_super_admin()


async def _seed_workflow() -> tuple[str, str]:
    """建一个 Agent 与一个工作流，返回 (工作流 code, Agent code)。"""
    tag = uuid.uuid4().hex[:8]
    code = f"wf-{tag}"
    agent_code = f"planner-{tag}"
    async with AdminSessionLocal() as db:
        db.add(
            Agent(
                tenant_id="default",
                code=agent_code,
                name="Planner",
                model="test-model",
                base_url="https://llm.example.com/v1",
                api_key_cipher="",
                system_prompt="p",
                tools=[],
                skills=[],
                enabled=1,
            )
        )
        db.add(
            Workflow(
                code=code,
                name="Layout Flow",
                description="",
                definition={
                    "entry": "step1",
                    "nodes": [
                        {
                            "id": "step1",
                            "type": "agent",
                            "label": "意图识别",
                            "agentCode": agent_code,
                        }
                    ],
                    "edges": [],
                },
                enabled=1,
            )
        )
        await db.commit()
    return code, agent_code


@pytest.mark.asyncio
async def test_canvas_save_persists_layout_and_label() -> None:
    """保存后 layout 坐标与节点 label 必须原样落库。"""
    client, _, _, csrf = await _client()
    code, agent_code = await _seed_workflow()
    definition = {
        "entry": "step1",
        "inputTemplate": "问：{{user_input}}",
        "nodes": [
            {
                "id": "step1",
                "type": "agent",
                "label": "意图识别",
                "agentCode": agent_code,
            }
        ],
        "edges": [],
        "layout": {
            "nodes": {"step1": {"x": 320, "y": 640}},
            "viewport": {"x": 12, "y": 34, "scale": 1.5},
        },
    }
    try:
        updated = await client.put(
            f"/admin/api/workflows/{code}",
            headers={"x-csrf-token": csrf},
            json={
                "name": "Layout Flow",
                "description": "",
                "enabled": True,
                "definition": definition,
                "locale": "zh-CN",
            },
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["ok"] is True
        async with AdminSessionLocal() as db:
            row = await db.scalar(
                sa.select(Workflow).where(Workflow.code == code)
            )
            assert row is not None
            assert row.definition["layout"]["nodes"]["step1"] == {
                "x": 320,
                "y": 640,
            }
            assert row.definition["layout"]["viewport"]["scale"] == 1.5
            assert row.definition["nodes"][0]["label"] == "意图识别"
            assert row.definition["inputTemplate"] == "问：{{user_input}}"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_canvas_save_reports_errors_as_json() -> None:
    """校验不过要回 400 + 逐条错误，让画布留在原地标红。"""
    client, _, _, csrf = await _client()
    code, _agent_code = await _seed_workflow()
    try:
        response = await client.put(
            f"/admin/api/workflows/{code}",
            headers={"x-csrf-token": csrf},
            json={
                "name": "Layout Flow",
                "description": "",
                "enabled": True,
                "definition": {
                    "entry": "step1",
                    "nodes": [
                        {
                            "id": "step1",
                            "type": "agent",
                            "agentCode": "does-not-exist",
                        }
                    ],
                    "edges": [],
                },
            },
        )
        assert response.status_code == 400, response.text
        payload = response.json()
        assert payload["ok"] is False
        assert payload["errors"], payload
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_canvas_save_requires_definition_object() -> None:
    """definition 不是 JSON 对象时也必须回 400，而不是 500。"""
    client, _, _, csrf = await _client()
    code, _agent_code = await _seed_workflow()
    try:
        response = await client.put(
            f"/admin/api/workflows/{code}",
            headers={"x-csrf-token": csrf},
            json={
                "name": "Layout Flow",
                "enabled": True,
                "definition": ["not", "an", "object"],
            },
        )
        assert response.status_code == 400, response.text
        assert response.json()["ok"] is False
        assert response.json()["errors"]
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_canvas_validate_reports_definition_errors() -> None:
    """实时校验：图不合法时给出错误，合法时给出 ok。"""
    client, _, _, csrf = await _client()
    _code, agent_code = await _seed_workflow()
    try:
        # 边指向不存在的节点 → 图不合法
        bad = await client.post(
            "/admin/api/workflows/validate",
            headers={"x-csrf-token": csrf},
            json={
                "definition": {
                    "entry": "step1",
                    "nodes": [
                        {
                            "id": "step1",
                            "type": "agent",
                            "agentCode": agent_code,
                        }
                    ],
                    "edges": [
                        {"from": "step1", "to": "ghost"}
                    ],
                },
            },
        )
        assert bad.status_code == 200, bad.text
        assert bad.json()["ok"] is False
        assert bad.json()["errors"]

        good = await client.post(
            "/admin/api/workflows/validate",
            headers={"x-csrf-token": csrf},
            json={
                "definition": {
                    "entry": "step1",
                    "nodes": [
                        {
                            "id": "step1",
                            "type": "agent",
                            "agentCode": agent_code,
                        }
                    ],
                    "edges": [],
                },
            },
        )
        assert good.status_code == 200, good.text
        assert good.json()["ok"] is True
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_canvas_validate_requires_a_definition_object() -> None:
    """缺 definition / 形状不对时回 400，不让校验端点 500。"""
    client, _, _, csrf = await _client()
    try:
        for payload in ({}, {"definition": None}, {"definition": "x"}):
            response = await client.post(
                "/admin/api/workflows/validate",
                headers={"x-csrf-token": csrf},
                json=payload,
            )
            assert response.status_code == 400, (payload, response.text)
            assert response.json()["ok"] is False
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_canvas_save_missing_workflow_returns_404() -> None:
    """不存在的编排返回 404，不泄露存在性差异。"""
    client, _, _, csrf = await _client()
    try:
        response = await client.put(
            "/admin/api/workflows/does-not-exist",
            headers={"x-csrf-token": csrf},
            json={"name": "n", "definition": {"nodes": [], "edges": []}},
        )
        assert response.status_code == 404, response.text
    finally:
        await client.aclose()


def test_unknown_pydantic_error_type_falls_back_to_chinese() -> None:
    """未覆盖的 pydantic 错误类型也要给中文，不能把英文原文透出去。"""
    from services.admin_web.workflow_validation import _pydantic_message

    assert (
        _pydantic_message("some_unknown_type", "Input should be ...", "a.x")
        == "字段 a.x 不合法"
    )
    assert (
        _pydantic_message("some_unknown_type", "Input should be ...", None)
        == "定义不合法"
    )


@pytest.mark.asyncio
async def test_workflow_update_validates_metadata_fields() -> None:
    """不带 definition 的 PUT 也要挡住空名称与非布尔 enabled。"""
    client, _, _, csrf = await _client()
    code, _agent_code = await _seed_workflow()
    try:
        blank = await client.put(
            f"/admin/api/workflows/{code}",
            headers={"x-csrf-token": csrf},
            json={"name": "   "},
        )
        assert blank.status_code == 400, blank.text
        body = blank.json()
        assert body["ok"] is False
        assert body["errors"][0]["field"] == "name"

        bad_bool = await client.put(
            f"/admin/api/workflows/{code}",
            headers={"x-csrf-token": csrf},
            json={"enabled": "false"},
        )
        assert bad_bool.status_code == 400, bad_bool.text
        assert bad_bool.json()["errors"][0]["field"] == "enabled"

        ok = await client.put(
            f"/admin/api/workflows/{code}",
            headers={"x-csrf-token": csrf},
            json={"name": "改名", "enabled": False},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["item"]["name"] == "改名"
    finally:
        await client.aclose()
