"""用户交互节点（interact）的回答接口：待答项查询与提交回答（V4.33）。

钉住四件事：

1. ``GET /api/runs/{id}/interaction`` 返回当前待答项（带选项与 allow_free_text），
   没有就返回 null——刷新页面后前端靠它重建选项卡片；
2. ``POST`` 一个选项 value → 落库 answered，回执带选项的展示文案（不是请求体里
   随便传的 label）；
3. 关闭了自由输入时给选项外的文本 → 400，且**不落库**；
4. 同一条提问答第二次 → 409（不能拉起第二个恢复任务）。
"""

from __future__ import annotations

import uuid

import httpx
import pytest
import sqlalchemy as sa

from app.api.routes import run_interaction
from app.config.db import SessionLocal
from app.main import create_app
from app.models.enums import RunStatus
from app.models.user import AppUser
from app.repo.conversation_repo import conversation_repo
from app.repo.run_repo import run_repo
from app.repo.run_user_input_repo import run_user_input_repo
from app.repo.workflow_repo import workflow_repo
from tests.conftest import authenticate_client

OPTIONS = [
    {"value": "noir", "label": "黑色幽默", "description": "冷峻讽刺"},
    {"value": "warm", "label": "温情", "description": ""},
]

WORKFLOW = {
    "entry": "ask",
    "nodes": [
        {
            "id": "ask",
            "type": "interact",
            "prompt": "想要什么风格？",
            "outputKey": "choice",
            "options": OPTIONS,
        },
    ],
    "edges": [],
    "inputTemplate": "{{user_input}}",
}


class FakeOrchestrator:
    """只记录「有没有被叫去恢复执行」的假编排器。"""

    def __init__(self) -> None:
        """初始化恢复记录。"""
        self.resumed: list[tuple[int, dict]] = []

    def spawn_resume(self, run_id: int, decision: dict) -> None:
        """记录一次恢复请求（不真跑图）。"""
        self.resumed.append((run_id, decision))


@pytest.fixture
async def client():
    """带终端用户会话的 HTTP 客户端。"""
    async with httpx.AsyncClient(
        base_url="http://testserver",
        transport=httpx.ASGITransport(app=create_app()),
    ) as c:
        await authenticate_client(c)
        yield c


@pytest.fixture
def orchestrator(monkeypatch):
    """把路由里的全局编排器换成假的：本文件只验接口，不跑图。"""
    fake = FakeOrchestrator()
    monkeypatch.setattr(run_interaction, "get_orchestrator", lambda: fake)
    return fake


async def _seed_run(*, with_pending: bool = True, allow_free_text: bool = False) -> int:
    """建一条 waiting 的 run（可选带一条待答交互记录）。

    Returns:
        run id。
    """
    async with SessionLocal() as db:
        user = await db.scalar(
            sa.select(AppUser).where(AppUser.status == "active").limit(1)
        )
        assert user is not None
        wf = await workflow_repo.get_by_code(db, "interact-wf")
        if wf is None:
            wf = await workflow_repo.create(
                db,
                code="interact-wf",
                name="交互用例工作流",
                description="",
                definition=WORKFLOW,
                enabled=1,
            )
        conv = await conversation_repo.create(
            db,
            session_id=f"interact-conv-{uuid.uuid4().hex}",
            workflow_id=wf.id,
            owner_user_id=user.id,
            title="交互用例",
        )
        run = await run_repo.create(
            db,
            conversation_id=conv.id,
            workflow_id=wf.id,
            status=RunStatus.WAITING.value,
            last_seq=3,
        )
        await db.commit()
        if with_pending:
            await run_user_input_repo.create(
                db,
                run.id,
                "ask",
                "想要什么风格？",
                options=OPTIONS,
                allow_free_text=allow_free_text,
            )
        return int(run.id)


async def test_get_pending_interaction_returns_options(client):
    """待答项带提问、选项与自由输入开关——前端照它画卡片。"""
    run_id = await _seed_run()

    resp = await client.get(f"/api/runs/{run_id}/interaction")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["node_id"] == "ask"
    assert body["prompt"] == "想要什么风格？"
    assert [o["value"] for o in body["options"]] == ["noir", "warm"]
    assert body["options"][0]["label"] == "黑色幽默"
    assert body["allow_free_text"] is False


async def test_get_pending_interaction_is_null_when_none(client):
    """没有待答项：200 + null（不是 404）。"""
    run_id = await _seed_run(with_pending=False)

    resp = await client.get(f"/api/runs/{run_id}/interaction")

    assert resp.status_code == 200
    assert resp.json() is None


async def test_answer_option_marks_answered_and_returns_label(client, orchestrator):
    """选中一个选项：回执带选项的展示文案，落库 answered，并触发恢复。"""
    run_id = await _seed_run()

    resp = await client.post(
        f"/api/runs/{run_id}/interaction", json={"value": "noir"}
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["value"] == "noir"
    assert body["label"] == "黑色幽默"
    assert body["free_text"] is False
    assert orchestrator.resumed and orchestrator.resumed[0][0] == run_id
    assert orchestrator.resumed[0][1]["value"] == "noir"

    async with SessionLocal() as db:
        pending = await run_user_input_repo.get_pending(db, run_id)
        assert pending is None, "回答后不该还有待答项"
        rows = await run_user_input_repo.list_by_run(db, run_id)
        assert [r.status for r in rows] == ["answered"]
        assert rows[0].answer_value == "noir"
        assert rows[0].answer_label == "黑色幽默"


async def test_answer_rejects_free_text_when_not_allowed(client, orchestrator):
    """关掉自由输入：选项外的文本回 400，不落库、不恢复。"""
    run_id = await _seed_run(allow_free_text=False)

    resp = await client.post(
        f"/api/runs/{run_id}/interaction", json={"value": "随便写点什么"}
    )

    assert resp.status_code == 400, resp.text
    assert "选项" in resp.json()["message"]
    assert orchestrator.resumed == []
    async with SessionLocal() as db:
        pending = await run_user_input_repo.get_pending(db, run_id)
        assert pending is not None, "被拒的回答不该把待答项收掉"


async def test_answer_accepts_free_text_when_allowed(client, orchestrator):
    """允许自由输入：选项外的文本按自由填写收下。"""
    run_id = await _seed_run(allow_free_text=True)

    resp = await client.post(
        f"/api/runs/{run_id}/interaction", json={"value": "想要赛博朋克"}
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["value"] == "想要赛博朋克"
    assert body["free_text"] is True
    assert orchestrator.resumed[0][1]["freeText"] is True


async def test_empty_answer_is_rejected(client, orchestrator):
    """空回答回 400。"""
    run_id = await _seed_run(allow_free_text=True)

    resp = await client.post(f"/api/runs/{run_id}/interaction", json={"value": "   "})

    assert resp.status_code == 400, resp.text
    assert orchestrator.resumed == []


async def test_second_answer_conflicts(client, orchestrator):
    """同一条提问答第二次回 409。"""
    run_id = await _seed_run()

    first = await client.post(
        f"/api/runs/{run_id}/interaction", json={"value": "noir"}
    )
    assert first.status_code == 200, first.text

    second = await client.post(
        f"/api/runs/{run_id}/interaction", json={"value": "warm"}
    )
    assert second.status_code == 409, second.text
    assert len(orchestrator.resumed) == 1