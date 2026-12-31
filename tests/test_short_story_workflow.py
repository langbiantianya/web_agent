"""短篇小说多智能体工作流（V4.29）。

四件事钉住：

- 管理端模板 ``short_story`` 是「设定 → 人工确认 → 写作 ↔ 审校 → 定稿 → 排版」，
  写作节点在审批节点之后，审校不通过用条件边打回写作（最多 3 轮）；
- 安装脚本装进实例的图定义用四个专用智能体、审批节点夹在设定与写作之间；
- 技能目录是合规的 Agent Skills 标准包（name = 目录名，脚本在 ``scripts/`` 下）；
- 排版脚本能把 stdin 的定稿渲染成带 frontmatter 的 Markdown 文件；
- 安装脚本对着管理面 API 跑两遍是幂等的（先建后更）。
"""

from __future__ import annotations

import subprocess
import sys
import uuid
from pathlib import Path

import httpx

from app.core.skill_import import extract_zip_safely, parse_skill_package
from app.core.skill_runtime import parse_skill_runtime
from app.core.workflow_def import WorkflowDefinition
from app.core.workflow_templates import (
    SHORT_STORY_APPROVAL_PROMPT,
    SHORT_STORY_ROLE_PROMPTS,
    build_template_definition,
)
from scripts import install_short_story_workflow as installer

FORMAT_SCRIPT = installer.SKILL_DIR / "scripts" / "format_markdown.py"


def test_short_story_template_gates_writing_behind_approval() -> None:
    """模板：设定 → 审批 → 写作 ↔ 审校 → 定稿 → 排版；靠 replace 换角色。"""
    definition = build_template_definition("short_story", "demo_agent")
    assert definition is not None
    assert [node["id"] for node in definition["nodes"]] == [
        "worldbuild",
        "confirm",
        "write",
        "review",
        "finalize",
        "format",
    ]
    nodes = {node["id"]: node for node in definition["nodes"]}
    assert nodes["confirm"]["type"] == "approval"
    assert nodes["confirm"]["prompt"] == SHORT_STORY_APPROVAL_PROMPT
    assert nodes["confirm"]["rejectTarget"] == "worldbuild"
    edges = {(e["from"], e["to"]): e.get("when", "") for e in definition["edges"]}
    assert set(edges) == {
        ("worldbuild", "confirm"),
        ("confirm", "write"),
        ("write", "review"),
        ("review", "write"),
        ("review", "finalize"),
        ("finalize", "format"),
    }
    assert 'contains(upstream.review, "结论：不通过")' in edges[("review", "write")]
    assert "visits.review < 3" in edges[("review", "write")]
    assert 'not contains(upstream.review, "结论：不通过")' in edges[
        ("review", "finalize")
    ]
    assert "visits.review >= 3" in edges[("review", "finalize")]
    assert definition["maxLoops"] == 3
    roles = {
        "worldbuild": "worldbuild",
        "write": "write",
        "review": "review",
        "finalize": "finalize",
        "format": "format",
    }
    for node_id, role in roles.items():
        overrides = nodes[node_id]["agentOverrides"]
        assert overrides["systemPromptMode"] == "replace"
        assert overrides["systemPrompt"] == SHORT_STORY_ROLE_PROMPTS[role]
    assert nodes["review"]["outputKey"] == "review"
    assert nodes["finalize"]["outputKey"] == "final_story"
    assert nodes["format"]["outputKey"] == "markdown"


async def test_short_story_installer_definition_uses_four_agents() -> None:
    """安装脚本：四个专用智能体 + 一个审批节点 + 审校回环，图规则一次通过。"""
    model = WorkflowDefinition.model_validate(installer.workflow_definition())
    by_id = {node.id: node for node in model.nodes}
    assert model.entry_id == "worldbuild"
    assert by_id["confirm"].is_approval
    assert [node.agentCode for node in model.nodes if not node.is_approval] == [
        installer.AGENT_CODES["worldbuild"],
        installer.AGENT_CODES["write"],
        installer.AGENT_CODES["review"],
        installer.AGENT_CODES["review"],
        installer.AGENT_CODES["format"],
    ]
    assert len(set(installer.AGENT_CODES.values())) == 4
    assert by_id["review"].outputKey == "review"
    assert by_id["finalize"].outputKey == "final_story"
    assert by_id["finalize"].agentOverrides is not None
    assert (
        by_id["finalize"].agentOverrides.systemPrompt
        == SHORT_STORY_ROLE_PROMPTS["finalize"]
    )
    typesetter = next(
        spec
        for spec in installer.agent_specs("endpoint", "model")
        if spec["code"] == installer.AGENT_CODES["format"]
    )
    assert typesetter["skills"] == [installer.SKILL_CODE]
    assert set(typesetter["tools"]) == {"skill_read", "skill_exec"}
    assert typesetter["maxToolRounds"] >= 3


def test_short_story_skill_package_matches_agent_skills_spec() -> None:
    """安装脚本打出的 zip 是标准技能目录包，能被导入路径原样解析。"""
    package = parse_skill_package(extract_zip_safely(installer.skill_zip_bytes()))
    assert package.frontmatter.name == installer.SKILL_CODE
    assert package.source_dir == installer.SKILL_CODE
    assert [path for path, _ in package.resources] == [
        "scripts/format_markdown.py"
    ]
    assert package.frontmatter.description
    assert parse_skill_runtime(package.frontmatter.metadata).profile == "fast"


def test_format_markdown_script_renders_markdown_file() -> None:
    """排版脚本：stdin 定稿 → 带 YAML frontmatter 的 Markdown 文件内容。"""
    story = (
        "# 夜航\n\n林岚推开旧书店的门，风铃响了三声。\n\n"
        "## 一、旧书\n\n书页在灯下自己翻了过去。\n\n"
        "## 二、归途\n\n天亮时，书合上了最后一页。\n"
    )
    done = subprocess.run(
        [
            sys.executable,
            str(FORMAT_SCRIPT),
            "--title",
            "夜航",
            "--author",
            "测试作者",
            "--date",
            "2026-12-30",
            "--toc",
        ],
        input=story,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(installer.SKILL_DIR),
    )
    assert done.returncode == 0, done.stderr
    output = done.stdout
    assert output.startswith('---\ntitle: "夜航"\nauthor: "测试作者"\n')
    assert 'date: "2026-12-30"\n' in output
    assert "word_count: " in output
    assert "\n# 夜航\n" in output
    assert "> 字数 " in output
    assert "## 目录" in output and "1. 一、旧书" in output
    assert output.rstrip().endswith("天亮时，书合上了最后一页。")


def test_invalid_raw_definition_reports_definition_field() -> None:
    """直接提交 definition 的创建路径失败时，错误要落在 definition 上。"""
    from services.admin_web.workflow_api_support import workflow_create_error

    error = workflow_create_error("invalid_definition")
    assert error.status_code == 400
    assert error.field_errors == {"definition": "invalid_definition"}


async def _admin_client() -> tuple[httpx.AsyncClient, str, str, str]:
    """建一个平台超级管理员账号与一个 LLM 连接，返回 (客户端, 用户名, 密码, 端点 code)。"""
    from app.core.crypto import encrypt
    from app.repo.llm_endpoint_repo import llm_endpoint_repo
    from services.admin_web.accounts import create_super_admin_account
    from services.admin_web.app import app as admin_asgi_app
    from services.admin_web.db import AdminSessionLocal
    from services.admin_web.notifications import DeliveryResult
    from services.admin_web.registry import seed_registry

    tag = uuid.uuid4().hex[:8]
    captured: dict[str, str] = {}
    username = f"story_{tag}"
    endpoint_code = f"story-llm-{tag}"

    async def sender(*, username: str, email: str, phone: str, password: str):
        """捕获随机生成的初始密码（测试登录用）。"""
        captured["password"] = password
        return DeliveryResult(email_status="sent", sms_status="skipped")

    async with AdminSessionLocal() as db:
        await seed_registry(db)
        await create_super_admin_account(
            db,
            username=username,
            email=f"{username}@example.com",
            phone=None,
            owner=False,
            password_sender=sender,
        )
        await llm_endpoint_repo.create(
            db,
            code=endpoint_code,
            name="Story test endpoint",
            base_url="https://api.example.com/v1",
            model="test-model",
            api_key_cipher=encrypt("sk-test"),
            priority=100,
            enabled=1,
        )
        await db.commit()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=admin_asgi_app),
        base_url="http://test",
        follow_redirects=False,
    )
    return client, username, captured["password"], endpoint_code


async def test_installer_is_idempotent_against_admin_api() -> None:
    """安装脚本走真实管理面 API：第一遍创建、第二遍更新，结果一致。"""
    from app.core.tools import set_optional_tools_enabled
    from app.repo.llm_endpoint_repo import llm_endpoint_repo
    from app.repo.skill_repo import skill_repo
    from services.admin_web.db import AdminSessionLocal

    client, username, password, endpoint_code = await _admin_client()
    set_optional_tools_enabled(True)
    api = installer.AdminClient(client, base_url="http://test")
    try:
        await api.login(username, password)
        first = await installer.install(
            api, endpoint_code=endpoint_code, model="test-model"
        )
        second = await installer.install(
            api, endpoint_code=endpoint_code, model="test-model"
        )
        assert first == second

        workflow = await api.get_optional(
            f"/admin/api/workflows/{installer.WORKFLOW_CODE}"
        )
        assert workflow is not None
        nodes = workflow["item"]["definition"]["nodes"]
        assert [node["id"] for node in nodes] == [
            "worldbuild",
            "confirm",
            "write",
            "review",
            "finalize",
            "format",
        ]
        assert any(
            edge["from"] == "review" and edge["to"] == "write" and edge.get("when")
            for edge in workflow["item"]["definition"]["edges"]
        )

        skill = await api.get_optional(f"/admin/api/skills/{installer.SKILL_CODE}")
        assert skill is not None
        assert skill["item"]["status"] == "published"
        assert skill["item"]["enabled"] is True

        entry = await api.get_optional(
            f"/admin/api/agents/{installer.ENTRY_AGENT_CODE}"
        )
        assert entry["item"]["workflowCode"] == installer.WORKFLOW_CODE

        typesetter = await api.get_optional(
            f"/admin/api/agents/{installer.AGENT_CODES['format']}"
        )
        assert set(typesetter["item"]["tools"]) == {"skill_read", "skill_exec"}
        assert typesetter["item"]["skills"] == [installer.SKILL_CODE]
    finally:
        try:
            await api.send_json(
                "PUT",
                f"/admin/api/agents/{installer.ENTRY_AGENT_CODE}",
                {"workflowCode": ""},
            )
            await client.delete(f"/admin/api/workflows/{installer.WORKFLOW_CODE}")
            for code in installer.AGENT_CODES.values():
                await client.delete(f"/admin/api/agents/{code}")
        finally:
            async with AdminSessionLocal() as db:
                await skill_repo.delete(db, installer.SKILL_CODE)
                await llm_endpoint_repo.delete(db, endpoint_code)
                await db.commit()
            set_optional_tools_enabled(False)
            await client.aclose()
