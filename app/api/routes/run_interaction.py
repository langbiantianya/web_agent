"""用户交互节点（interact）的提问与回答接口（V4.33）。

工作流走到 ``interact`` 节点会挂起（run 置为 ``waiting``，并发 ``interact_required``
事件），客户端据此画出选项卡片；用户点一个选项或自己填一段话，
``POST /api/runs/{id}/interaction`` 把回答落库并在后台恢复图执行。

与审批接口（``/api/runs/{id}/approval``）同构，差别只有两点：

- 没有会签 / 超时：一条提问只有一次回答；
- 回答可以是某个选项的 ``value``，也可以是自由文本（只有节点
  ``allowFreeText=true`` 时才接受——否则必须从给出的选项里选）。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import CurrentUserDep, DbSession
from app.api.routes.run import _await_waiting
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.orchestrator import get_orchestrator
from app.core.run_hub import get_hub
from app.models.enums import EventType, RunStatus
from app.repo.run_repo import run_repo
from app.repo.run_user_input_repo import run_user_input_repo
from app.schemas.conversation import InteractAnswerIn, InteractAnswerOut, InteractOut

router = APIRouter(prefix="/api/runs", tags=["runs"])

#: 自由填写答案的长度上限（与节点 prompt 的长度上限同一量级）。
MAX_FREE_TEXT_CHARS = 2000


def _to_out(row) -> InteractOut:
    """把 ``run_user_input`` 行转成接口对象（列名与对外字段名不同，手工映射）。"""
    raw_options = row.options_json
    options = (
        [dict(item) for item in raw_options if isinstance(item, dict)]
        if isinstance(raw_options, list)
        else []
    )
    return InteractOut(
        id=row.id,
        run_id=row.run_id,
        node_id=row.node_id,
        status=row.status,
        prompt=row.prompt or "",
        options=options,
        allow_free_text=bool(row.allow_free_text),
        created_at=row.created_at,
    )


@router.get("/{run_id}/interaction", response_model=InteractOut | None)
async def get_pending_interaction(
    run_id: int, db: DbSession, user: CurrentUserDep
) -> InteractOut | None:
    """当前待回答的交互提问；没有就返回 null（HTTP 200 + body null）。

    页面刷新后靠它重建选项卡片——SSE 断了不代表提问消失了，run 还挂着等人答。
    """
    run = await run_repo.get_for_user(db, run_id, user.user_id)
    if run is None:
        raise NotFoundError(f"run 不存在：{run_id}")
    row = await run_user_input_repo.get_pending(db, run_id)
    if row is None:
        return None
    return _to_out(row)


@router.post("/{run_id}/interaction", response_model=InteractAnswerOut)
async def answer_interaction(
    run_id: int,
    body: InteractAnswerIn,
    db: DbSession,
    user: CurrentUserDep,
) -> InteractAnswerOut:
    """提交对交互提问的回答：落库后**立刻在后台恢复**图执行。

    回答不合规时**不落库、不恢复**：空回答、关闭了自由输入却给了选项外的文本、
    自由文本过长都回 400；没有待答项或已被别人答过回 409。

    Args:
        run_id: 要回答的 run。
        body: 回答内容（``value`` 命中选项按选项处理，否则按自由填写处理）。
        db: 请求级数据库会话。

    Raises:
        NotFoundError: run 不存在。
        ConflictError: run 不在等待回答，或这条提问已被回答 / 作废。
        BadRequestError: 回答为空、不在选项里（且不允许自由填写）或过长。
    """
    run = await run_repo.get_for_user(db, run_id, user.user_id)
    if run is None:
        raise NotFoundError(f"run 不存在：{run_id}")

    # 与审批同一处竞态：编排器「建待答记录 → emit 事件 → 置 waiting」之间有几
    # 毫秒，客户端看到事件就点选项时 run 可能还是 running。先等状态落上。
    if run.status != RunStatus.WAITING.value:
        run = await _await_waiting(db, run_id, user.user_id, timeout=5.0)
        if run is None:
            raise NotFoundError(f"run 不存在：{run_id}")
        if run.status != RunStatus.WAITING.value:
            raise ConflictError(f"run 当前状态是 {run.status}，不在等待用户回答")

    pending = await run_user_input_repo.get_pending(db, run_id)
    if pending is None:
        raise ConflictError("该 run 没有等待回答的交互节点（可能已被回答）")
    # 先把要用的字段取出来：后面的写入会 commit，ORM 对象随之过期。
    interaction_id = pending.id
    node_id = pending.node_id
    allow_free_text = bool(pending.allow_free_text)
    raw_options = pending.options_json if isinstance(pending.options_json, list) else []
    known = {
        str(item.get("value")): item
        for item in raw_options
        if isinstance(item, dict) and item.get("value") is not None
    }

    raw_value = (body.value or "").strip()
    if not raw_value:
        raise BadRequestError("回答不能为空：请选择一个选项，或自己填写一段话")
    if raw_value in known:
        option = known[raw_value]
        value = raw_value
        label = str(option.get("label") or "").strip() or raw_value
        free_text = False
    else:
        if not allow_free_text:
            raise BadRequestError("这个提问只能从给出的选项里选一个")
        if len(raw_value) > MAX_FREE_TEXT_CHARS:
            raise BadRequestError(f"回答过长（最多 {MAX_FREE_TEXT_CHARS} 字）")
        value = raw_value
        label = raw_value
        free_text = True

    answered = await run_user_input_repo.answer(
        db, interaction_id, value, label, user.username
    )
    if answered is None:
        # 条件更新没命中：另一个标签页 / 另一个人抢先答了。不能放行——放行就会
        # 拉起第二个恢复任务，两个任务并发驱动同一条 LangGraph thread。
        raise ConflictError("该回答已被提交过（可能在另一个窗口里）")

    await get_hub().emit(
        run_id,
        EventType.INTERACT_ANSWERED,
        {
            "node": node_id,
            "value": value,
            "label": label,
            "freeText": free_text,
            "answeredBy": user.username,
        },
    )
    get_orchestrator().spawn_resume(
        run_id,
        {
            "value": value,
            "label": label,
            "freeText": free_text,
            "answeredBy": user.username,
        },
    )

    return InteractAnswerOut(
        run_id=run_id,
        interaction_id=interaction_id,
        node_id=node_id,
        value=value,
        label=label,
        free_text=free_text,
        answered_by=user.username,
    )