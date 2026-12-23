"""技能正文注入提示词的端到端验证（设计文档 §22.6）。

要钉住的命题只有一个：**发给模型的 messages 里，技能正文确实在**。

单元测试能证明「拼装函数产出正确」，但证明不了「编排器真的把它拼进了发给模型的
请求里」——这两者之间隔着一层 messages 构造，而那层一旦漏掉，技能就是个摆设，
还不会报错。

所以这里起**真实 uvicorn + 假模型**，直接断言假模型收到的请求体。

LLM 后端是真实的 OpenAI 兼容 HTTP 服务（:mod:`tests.fake_llm`），应用侧也起
真实 uvicorn：``httpx`` 的 ``ASGITransport`` 会把整个响应体缓冲完才返回，SSE
这种流式响应会被彻底堵死。
"""

from __future__ import annotations

import asyncio
import json
import socket
import time

import httpx
import pytest
import uvicorn

from app.config.db import SessionLocal
from app.repo.skill_repo import skill_repo
from tests.conftest import admin_api_app, authenticate_admin, authenticate_client
from tests.fake_llm import FakeLLM


def _free_port() -> int:
    """向 OS 借一个空闲端口：固定端口会撞上残留进程或并行用例。"""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
async def server():
    """在**测试自己的事件循环**里跑一个真实的 uvicorn 服务。"""
    port = _free_port()
    config = uvicorn.Config(
        admin_api_app(), host="127.0.0.1", port=port, log_level="error"
    )
    srv = uvicorn.Server(config)
    task = asyncio.create_task(srv.serve())

    deadline = time.time() + 15
    while time.time() < deadline and not getattr(srv, "started", False):
        await asyncio.sleep(0.02)
    if not getattr(srv, "started", False):
        srv.should_exit = True
        await asyncio.wait_for(task, timeout=10)
        raise RuntimeError("应用启动超时")

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.should_exit = True
        await asyncio.wait_for(task, timeout=15)


@pytest.fixture
async def client(server: str):
    """真实 HTTP 客户端（真 socket，不是 ASGITransport）。"""
    async with httpx.AsyncClient(base_url=server, timeout=30) as c:
        await authenticate_admin(c)
        await authenticate_client(c)
        yield c


@pytest.fixture
async def llm_factory():
    """按用例创建独立的假 LLM，用完统一停掉。"""
    started: list[FakeLLM] = []

    async def _make(**kwargs) -> FakeLLM:
        """起一个假 LLM 并登记到清理列表。"""
        s = FakeLLM(**kwargs)
        s.start()
        started.append(s)
        return s

    yield _make

    for s in started:
        s.stop()


# ------------------------------------------------------------------ helpers


async def _make_skill(code: str, body: str) -> str:
    """建一个技能，返回它的 code。"""
    async with SessionLocal() as db:        await skill_repo.create(
            db,
            code=code,
            name=code,
            description="演示技能",
            body=body,
            content_hash="h",
            origin="manual",
        )
    return code


async def _make_agent(
    client: httpx.AsyncClient,
    code: str,
    llm: FakeLLM,
    skills: list[str] | None = None,
    tools: list[str] | None = None,
    skill_mode: str | None = None,
):
    """建一个指向假 LLM 的 Agent。"""
    payload = {
        "code": code,
        "name": f"Agent {code}",
        "system_prompt": f"你是 {code}",
        "model": "fake-model",
        "base_url": llm.base_url,
        "api_key": "test-key",
    }
    if skills is not None:
        payload["skills"] = skills
    if tools is not None:
        payload["tools"] = tools
    if skill_mode is not None:
        payload["skill_mode"] = skill_mode
    r = await client.post("/api/agents", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


async def _make_workflow(
    client: httpx.AsyncClient,
    codes: list[str],
    overrides: dict[str, dict] | None = None,
):
    """按给定顺序串一条线性流水线；``overrides`` 给指定节点挂 agentOverrides。"""
    nodes = [
        {
            "id": c,
            "agentCode": c,
            "outputKey": f"{c}_out",
            **({"agentOverrides": overrides[c]} if overrides and c in overrides else {}),
        }
        for c in codes
    ]
    edges = [{"from": a, "to": b} for a, b in zip(codes, codes[1:])]
    r = await client.post(
        "/api/workflows",
        json={
            "code": f"wf_{'_'.join(codes)}",
            "name": "技能流水线",
            "definition": {
                "entry": codes[0],
                "nodes": nodes,
                "edges": edges,
                "inputTemplate": "问题：{{user_input}}",
            },
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _new_conversation(client: httpx.AsyncClient, wf_code: str):
    """开一个新会话。"""
    r = await client.post(
        "/api/conversations", json={"workflow_code": wf_code}
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _ticket(client: httpx.AsyncClient, run_id: int) -> str:
    """取一张一次性 SSE 凭证。"""
    r = await client.post(
        "/api/auth/sse-ticket",
        json={"run_id": run_id},
        headers={"X-CSRF-Token": client.cookies.get("wa_csrf") or ""},
    )
    assert r.status_code == 200, r.text
    return r.json()["ticket"]


async def _read_sse(client: httpx.AsyncClient, url: str) -> list[tuple[str, int, dict]]:
    """读取 SSE 流，返回 [(event, id, data), ...]。"""
    out: list[tuple[str, int, dict]] = []
    async with client.stream("GET", url) as resp:
        assert resp.status_code == 200, await resp.aread()
        event, eid = "message", 0
        async for line in resp.aiter_lines():
            line = line.rstrip("\r")
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("id:"):
                eid = int(line[3:].strip())
            elif line.startswith("data:"):
                out.append((event, eid, json.loads(line[5:].strip())))
                if event in ("done", "error"):
                    break
    return out


# -------------------------------------------------------------------- 测试


async def test_skill_body_is_injected_as_own_system_message(
    client: httpx.AsyncClient, llm_factory
):
    """技能正文作为**独立的一条** system 消息，夹在系统提示词与历史之间。

    顺序是 system_prompt → 技能正文 → 会话历史 → user 输入。技能正文独立成条
    是为了后台「生效提示词预览」与实际发送逐字一致——拼进 system_prompt 字段的
    做法会让运营看到的和模型收到的不一样。
    """
    llm = await llm_factory(texts=["收到"])
    await _make_skill("inj_skill", "技能正文：先读 metrics 再下结论。")

    await _make_agent(client, "inj_agent", llm, skills=["inj_skill"])
    wf = await _make_workflow(client, ["inj_agent"])
    conv = await _new_conversation(client, wf["code"])
    sent = await client.post(
        f"/api/conversations/{conv['id']}/messages", json={"content": "算一下"}
    )
    assert sent.status_code == 202, sent.text
    run_id = sent.json()["run_id"]
    ticket = await _ticket(client, run_id)
    events = await _read_sse(
        client, f"/api/runs/{run_id}/stream?ticket={ticket}&last_seq=0"
    )
    assert events[-1][0] == "done", events

    messages = llm.calls[0]["messages"]
    assert messages[0]["role"] == "system"
    assert messages[0]["content"] == "你是 inj_agent"
    assert messages[1]["role"] == "system"
    assert "技能正文：先读 metrics 再下结论。" in messages[1]["content"]
    assert messages[-1]["role"] == "user"
    assert "算一下" in messages[-1]["content"]


async def test_no_skill_means_no_skill_system_message(
    client: httpx.AsyncClient, llm_factory
):
    """没绑技能时不注入技能正文——system 消息只剩提示词与运行时上下文（V4.13）。"""
    llm = await llm_factory(texts=["收到"])
    await _make_agent(client, "noskill_agent", llm)
    wf = await _make_workflow(client, ["noskill_agent"])
    conv = await _new_conversation(client, wf["code"])
    sent = await client.post(
        f"/api/conversations/{conv['id']}/messages", json={"content": "你好"}
    )
    assert sent.status_code == 202, sent.text
    run_id = sent.json()["run_id"]
    ticket = await _ticket(client, run_id)
    await _read_sse(client, f"/api/runs/{run_id}/stream?ticket={ticket}&last_seq=0")

    messages = llm.calls[0]["messages"]
    assert messages[0]["content"] == "你是 noskill_agent"
    systems = [m["content"] for m in messages if m["role"] == "system"]
    assert len(systems) == 2, systems
    assert systems[0] == "你是 noskill_agent"
    assert "【运行时上下文】" in systems[1]
    assert "【工具使用】" not in systems[1]


async def test_runtime_context_is_injected_into_messages(
    client: httpx.AsyncClient, llm_factory
):
    """运行时上下文（V4.13）：当前时间与知识截止提醒真的发给了模型。

    配了可用工具的 Agent 还会多一段「工具使用」准则；没配工具的 Agent
    不该被告知「去用工具」——两条都在假模型实际收到的请求体里断言。
    """
    llm = await llm_factory(texts=["收到", "收到"])
    await _make_agent(client, "ctx_plain", llm)
    await _make_agent(client, "ctx_tool", llm, tools=["calc"])

    for code in ("ctx_plain", "ctx_tool"):
        wf = await _make_workflow(client, [code])
        conv = await _new_conversation(client, wf["code"])
        sent = await client.post(
            f"/api/conversations/{conv['id']}/messages",
            json={"content": "今天几号"},
        )
        assert sent.status_code == 202, sent.text
        run_id = sent.json()["run_id"]
        ticket = await _ticket(client, run_id)
        events = await _read_sse(
            client, f"/api/runs/{run_id}/stream?ticket={ticket}&last_seq=0"
        )
        assert events[-1][0] == "done", events

    plain = [m["content"] for m in llm.calls[0]["messages"] if m["role"] == "system"]
    runtime_plain = [c for c in plain if "【运行时上下文】" in c]
    assert len(runtime_plain) == 1, plain
    assert "当前时间：" in runtime_plain[0]
    assert "【工具使用】" not in runtime_plain[0]

    tooled = [m["content"] for m in llm.calls[1]["messages"] if m["role"] == "system"]
    runtime_tooled = [c for c in tooled if "【运行时上下文】" in c]
    assert len(runtime_tooled) == 1, tooled
    assert "【工具使用】" in runtime_tooled[0]


async def test_disabled_skill_is_not_injected(
    client: httpx.AsyncClient, llm_factory
):
    """停用的技能不进提示词——绑着不等于生效。"""
    llm = await llm_factory(texts=["收到"])
    await _make_skill("off_inj", "停用技能的正文不该出现。")
    await _make_agent(client, "off_agent", llm, skills=["off_inj"])
    # 技能建好后停用
    async with SessionLocal() as db:
        from app.repo.skill_repo import skill_repo as repo

        await repo.update(db, "off_inj", {"enabled": 0})

    wf = await _make_workflow(client, ["off_agent"])
    conv = await _new_conversation(client, wf["code"])
    sent = await client.post(
        f"/api/conversations/{conv['id']}/messages", json={"content": "你好"}
    )
    assert sent.status_code == 202, sent.text
    run_id = sent.json()["run_id"]
    ticket = await _ticket(client, run_id)
    await _read_sse(client, f"/api/runs/{run_id}/stream?ticket={ticket}&last_seq=0")

    messages = llm.calls[0]["messages"]
    assert "停用技能的正文不该出现。" not in json.dumps(messages, ensure_ascii=False)


async def test_skipped_skill_emits_event(
    client: httpx.AsyncClient, llm_factory, monkeypatch
):
    """技能被预算挡掉时，事件流里有一条 `skill_skipped` 说明是哪个、为什么。

    技能被**静默**丢掉是最坏的一种情况：配置里明明绑了，模型却没拿到任何
    指令，而界面上看不出任何异常。
    """
    from app.config.settings import settings

    monkeypatch.setattr(settings, "skill_max_count", 1)
    llm = await llm_factory(texts=["收到"])
    await _make_skill("skip_first", "第一个技能。")
    await _make_skill("skip_second", "第二个技能。")

    await _make_agent(
        client, "skip_agent", llm, skills=["skip_first", "skip_second"]
    )
    wf = await _make_workflow(client, ["skip_agent"])
    conv = await _new_conversation(client, wf["code"])
    sent = await client.post(
        f"/api/conversations/{conv['id']}/messages", json={"content": "你好"}
    )
    assert sent.status_code == 202, sent.text
    run_id = sent.json()["run_id"]
    ticket = await _ticket(client, run_id)
    events = await _read_sse(
        client, f"/api/runs/{run_id}/stream?ticket={ticket}&last_seq=0"
    )

    skipped = [d for e, _, d in events if e == "skill_skipped"]
    assert skipped, [e for e, _, _ in events]
    assert skipped[0]["skill"] == "skip_second"
    assert "上限" in skipped[0]["reason"]

    # 被挡掉的技能正文确实没进提示词
    messages = llm.calls[0]["messages"]
    assert "第一个技能。" in json.dumps(messages, ensure_ascii=False)
    assert "第二个技能。" not in json.dumps(messages, ensure_ascii=False)




async def test_progressive_skill_catalog_reaches_model_without_body(
    client: httpx.AsyncClient, llm_factory
):
    """V4.15：渐进披露只发技能目录，并自动暴露 skill_read 工具。"""
    llm = await llm_factory(texts=["收到"])
    await _make_skill("prog_catalog", "PROGRESSIVE-BODY-SHOULD-NOT-APPEAR")
    await _make_agent(
        client,
        "prog_agent",
        llm,
        skills=["prog_catalog"],
        skill_mode="progressive",
    )
    wf = await _make_workflow(client, ["prog_agent"])
    conv = await _new_conversation(client, wf["code"])
    sent = await client.post(
        f"/api/conversations/{conv['id']}/messages", json={"content": "你好"}
    )
    assert sent.status_code == 202, sent.text
    run_id = sent.json()["run_id"]
    ticket = await _ticket(client, run_id)
    await _read_sse(
        client, f"/api/runs/{run_id}/stream?ticket={ticket}&last_seq=0"
    )

    request = llm.calls[0]
    blob = json.dumps(request["messages"], ensure_ascii=False)
    assert "【可用技能】" in blob
    assert "prog_catalog" in blob
    assert "PROGRESSIVE-BODY-SHOULD-NOT-APPEAR" not in blob
    tool_names = [t["function"]["name"] for t in request.get("tools") or []]
    assert "skill_read" in tool_names


async def test_progressive_skill_read_tool_injects_body(
    client: httpx.AsyncClient, llm_factory
):
    """模型调用 skill_read 后，技能正文作为 tool 结果回灌。"""
    llm = await llm_factory(
        texts=["", "读完了"],
        tool_calls_plan=[
            [
                {
                    "id": "call_skill",
                    "name": "skill_read",
                    "arguments": json.dumps({"skill": "prog_read"}),
                }
            ]
        ],
    )
    await _make_skill("prog_read", "SKILL-READ-BODY")
    await _make_agent(
        client,
        "prog_read_agent",
        llm,
        skills=["prog_read"],
        skill_mode="progressive",
    )
    wf = await _make_workflow(client, ["prog_read_agent"])
    conv = await _new_conversation(client, wf["code"])
    sent = await client.post(
        f"/api/conversations/{conv['id']}/messages", json={"content": "用技能"}
    )
    assert sent.status_code == 202, sent.text
    run_id = sent.json()["run_id"]
    ticket = await _ticket(client, run_id)
    events = await _read_sse(
        client, f"/api/runs/{run_id}/stream?ticket={ticket}&last_seq=0"
    )
    assert events[-1][0] == "done", events
    assert len(llm.calls) >= 2
    tool_messages = [
        m for m in llm.calls[1]["messages"] if m.get("role") == "tool"
    ]
    assert any("SKILL-READ-BODY" in (m.get("content") or "") for m in tool_messages)


async def test_workflow_node_agent_overrides_reach_llm_request(
    client: httpx.AsyncClient, llm_factory
):
    """V4.15：节点级覆盖在运行时真的改变了提示词与模型参数。"""
    llm = await llm_factory(texts=["收到"])
    await _make_agent(client, "override_agent", llm)
    wf = await _make_workflow(
        client,
        ["override_agent"],
        overrides={
            "override_agent": {
                "systemPrompt": "本步骤只输出结论",
                "temperature": 0.15,
                "maxTokens": 1234,
                "maxToolRounds": 1,
            }
        },
    )
    conv = await _new_conversation(client, wf["code"])
    sent = await client.post(
        f"/api/conversations/{conv['id']}/messages", json={"content": "开始"}
    )
    assert sent.status_code == 202, sent.text
    run_id = sent.json()["run_id"]
    ticket = await _ticket(client, run_id)
    events = await _read_sse(
        client, f"/api/runs/{run_id}/stream?ticket={ticket}&last_seq=0"
    )
    assert events[-1][0] == "done", events

    request = llm.calls[0]
    assert request["messages"][0]["content"] == "你是 override_agent\n\n本步骤只输出结论"
    assert request["temperature"] == 0.15
    assert request["max_tokens"] == 1234


def test_split_for_compaction_keeps_recent_messages() -> None:
    """摘要只覆盖旧消息，最近原文必须保留。"""
    from types import SimpleNamespace

    from app.core.context_compaction import split_for_compaction

    messages = [
        SimpleNamespace(id=i, token_count=10, content=f"m{i}") for i in range(6)
    ]
    old, kept = split_for_compaction(
        messages, keep_tokens=25, max_keep_messages=3
    )
    assert [m.id for m in old] == [0, 1, 2, 3]
    assert [m.id for m in kept] == [4, 5]


async def test_long_conversation_is_compacted_into_summary(
    client: httpx.AsyncClient, llm_factory, monkeypatch
):
    """长会话写入滚动摘要，后续 run 把摘要作为 system 上下文发给模型。"""
    from app.config.db import SessionLocal
    from app.config.settings import settings
    from app.repo.conversation_repo import conversation_repo

    llm = await llm_factory(texts=["第一轮回复", "第二轮回复", "旧对话摘要", "第三轮回复"])
    await _make_agent(client, "compact_agent", llm)
    wf = await _make_workflow(client, ["compact_agent"])
    conv = await _new_conversation(client, wf["code"])

    async def _send_and_wait(text: str) -> None:
        for _ in range(50):
            sent = await client.post(
                f"/api/conversations/{conv['id']}/messages", json={"content": text}
            )
            if sent.status_code == 202:
                break
            # done 事件先于 run 状态回写，紧接着发下一条会短暂 409。
            assert sent.status_code == 409, sent.text
            await asyncio.sleep(0.1)
        assert sent.status_code == 202, sent.text
        run_id = sent.json()["run_id"]
        ticket = await _ticket(client, run_id)
        events = await _read_sse(
            client, f"/api/runs/{run_id}/stream?ticket={ticket}&last_seq=0"
        )
        assert events[-1][0] == "done", events

    await _send_and_wait("第一条")
    await _send_and_wait("第二条")
    monkeypatch.setattr(settings, "context_compact_trigger_tokens", 5)
    monkeypatch.setattr(settings, "context_compact_keep_tokens", 10)
    await _send_and_wait("第三条")

    assert len(llm.calls) >= 4
    final_messages = llm.calls[-1]["messages"]
    assert any(
        m.get("role") == "system"
        and "【历史对话摘要】" in (m.get("content") or "")
        and "旧对话摘要" in (m.get("content") or "")
        for m in final_messages
    )
    async with SessionLocal() as db:
        row = await conversation_repo.get_by_id(db, conv["id"])
        assert row is not None
        assert row.context_summary == "旧对话摘要"
        assert (row.context_summary_upto_id or 0) > 0
