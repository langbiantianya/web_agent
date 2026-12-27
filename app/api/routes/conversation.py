"""会话与消息路由（设计文档 §8）。"""

from __future__ import annotations

import asyncio
import logging
import uuid

from fastapi import APIRouter, Query
from sqlalchemy.exc import OperationalError

from app.api.deps import CurrentUserDep, DbSession
from app.core.errors import ConflictError, NotFoundError, SensitiveContentError
from app.core.orchestrator import get_orchestrator
from app.core.sensitive import screen_text
from app.models.enums import MessageRole, MessageStatus, RunStatus
from app.repo.agent_repo import agent_repo
from app.repo.conversation_repo import conversation_repo
from app.repo.message_repo import message_repo
from app.repo.run_repo import run_repo
from app.repo.workflow_repo import workflow_repo
from app.schemas.conversation import (
    ActiveRunOut,
    ConversationCreate,
    ConversationOut,
    MessageOut,
    SendMessageIn,
    SendMessageOut,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/conversations", tags=["conversations"])


def _is_sqlite_locked(exc: BaseException) -> bool:
    """SQLite 的写-写冲突（``database is locked``）。

    审查 M1：两个并发请求同时写同一会话时，SQLite 的 deferred 事务可能直接报
    ``database is locked``（不经过 busy handler）。这属于「并发冲突」而不是
    服务内部故障，应映射成 409 让客户端重试，而不是 500。
    """
    return "database is locked" in str(exc).lower()


async def _resolve_entry_workflow(db, payload: ConversationCreate, tenant_id: str):
    """把「工作流入口」或「智能体入口」都解析成一条可跑的工作流（V4.14）。

    智能体入口走的是它绑定的**默认编排**（``agent.workflow_code``）：现代
    智能体不是一条提示词，而是「指令 + 能力 + 编排」——会话真正跑的仍然是
    那条工作流。没有绑定编排的智能体（只有提示词的旧式配置）不能作为入口，
    直接 409 说清楚，而不是悄悄退化成单节点跑一次。

    智能体查询按**调用方所在租户**过滤（V4.24）：``agent.code`` 只在租户内
    唯一，不带租户条件就会命中别的租户的同名 Agent，等于跨租户把会话绑上去。

    Args:
        db: 数据库会话。
        payload: 建会话请求。
        tenant_id: 调用方租户。

    Returns:
        可作为会话入口的工作流行。
    """
    if payload.agent_code:
        agent = await agent_repo.get_by_code(db, payload.agent_code, tenant_id)
        if agent is None:
            raise NotFoundError(f"智能体不存在：{payload.agent_code}")
        if not agent.enabled:
            raise ConflictError(f"智能体已停用：{payload.agent_code}")
        if not agent.workflow_code:
            raise ConflictError(
                f"智能体尚未绑定编排工作流：{payload.agent_code}"
            )
        wf = await workflow_repo.get_by_code(db, agent.workflow_code)
        if wf is None:
            raise ConflictError(
                f"智能体绑定的编排工作流不存在：{agent.workflow_code}"
            )
        if not wf.enabled:
            raise ConflictError(f"智能体绑定的编排工作流已停用：{wf.code}")
        return wf
    wf = await workflow_repo.get_by_code(db, payload.workflow_code or "")
    if wf is None:
        raise NotFoundError(f"Workflow 不存在：{payload.workflow_code}")
    if not wf.enabled:
        raise ConflictError(f"Workflow 已停用：{payload.workflow_code}")
    return wf


@router.post("", response_model=ConversationOut, status_code=201)
async def create_conversation(
    payload: ConversationCreate, db: DbSession, user: CurrentUserDep
) -> ConversationOut:
    """创建会话。前端持有 session_id，用于刷新后重新定位会话。

    入口可以是工作流，也可以是一个绑定了编排工作流的**智能体**（V4.14）。
    """
    wf = await _resolve_entry_workflow(db, payload, user.tenant_id)

    session_id = payload.session_id or uuid.uuid4().hex
    if await conversation_repo.get_by_session_in_tenant(
        db, session_id, user.tenant_id
    ):
        raise ConflictError(f"session_id 已存在：{session_id}")

    conv = await conversation_repo.create(
        db,
        session_id=session_id,
        workflow_id=wf.id,
        tenant_id=user.tenant_id,
        owner_user_id=user.user_id,
        title=payload.title,
    )
    return ConversationOut.model_validate(conv)


@router.get("/by-session/{session_id}", response_model=ConversationOut)
async def get_conversation_by_session(
    session_id: str, db: DbSession, user: CurrentUserDep
) -> ConversationOut:
    """按 session_id 查询会话，不存在返回 404。

    session_id 由前端持有（创建时生成或复用），页面刷新后靠它重新定位会话，
    因此它是会话的对外身份，不要用自增 id 替代。拿到会话后再取
    ``active-run`` 与历史消息，即「会话级别恢复」的两步。
    """
    conv = await conversation_repo.get_by_session_for_user(
        db, session_id, user.tenant_id, user.user_id
    )
    if conv is None:
        raise NotFoundError(f"会话不存在：{session_id}")
    return ConversationOut.model_validate(conv)


@router.get("", response_model=list[ConversationOut])
async def list_conversations(
    db: DbSession,
    user: CurrentUserDep,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[ConversationOut]:
    """列出当前登录用户的会话，分页 limit/offset，响应不含总数。"""
    items = await conversation_repo.list_for_user(
        db, user.tenant_id, user.user_id, limit, offset
    )
    return [ConversationOut.model_validate(c) for c in items]


@router.get("/{conversation_id}/messages", response_model=list[MessageOut])
async def list_messages(
    conversation_id: int,
    db: DbSession,
    user: CurrentUserDep,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[MessageOut]:
    """会话历史——「会话级别恢复」的第一层：页面刷新后先把历史拉回来。"""
    conv = await conversation_repo.get_for_user(
        db, conversation_id, user.tenant_id, user.user_id
    )
    if conv is None:
        raise NotFoundError(f"会话不存在：{conversation_id}")
    msgs = await message_repo.list_by_conversation(db, conversation_id, limit, offset)
    return [MessageOut.model_validate(m) for m in msgs]


@router.get("/{conversation_id}/active-run", response_model=ActiveRunOut | None)
async def get_active_run(
    conversation_id: int, db: DbSession, user: CurrentUserDep
) -> ActiveRunOut | None:
    """进行中的 run——「会话级别恢复」的第二层。

    拿到 runId 后即可用 last_seq=0 走流级别续传，服务端会把历史事件全部回放。
    没有进行中的 run 时返回 null（HTTP 200 + body null）。
    """
    conv = await conversation_repo.get_for_user(
        db, conversation_id, user.tenant_id, user.user_id
    )
    if conv is None:
        raise NotFoundError(f"会话不存在：{conversation_id}")
    run = await run_repo.get_active_by_conversation(db, conversation_id)
    if run is None:
        return None
    return ActiveRunOut(
        run_id=run.id,
        status=run.status,
        current_node=run.current_node,
        last_seq=run.last_seq or 0,
        stream_url=f"/api/runs/{run.id}/stream",
    )


@router.post("/{conversation_id}/messages", response_model=SendMessageOut, status_code=202)
async def send_message(
    conversation_id: int,
    payload: SendMessageIn,
    db: DbSession,
    user: CurrentUserDep,
) -> SendMessageOut:
    """发送消息：落库用户消息 + 建 run，然后**立即返回**，生成在后台跑。

    同一个会话不允许并发两个 run（409），避免两个 run 交叉写事件流。
    """
    # 敏感词前置过滤（V3.4）：拦在**最前面**。被拦下的消息不进库、不建 run、
    # 不消耗任何 token——拦在后面就等于「先跑完模型再把结果扔掉」，白烧一次
    # 模型调用，还把敏感内容送到了模型那里。
    #
    # **放线程里跑**：判定是纯 CPU，但一条长消息要 20 ms 左右，同步跑在事件
    # 循环里就是整个 worker 停摆——同进程所有 SSE 流、心跳、API 请求一起卡住。
    verdict = await asyncio.to_thread(screen_text, payload.content)
    if verdict is not None and verdict.hit:
        # 只记分数和位置，**不记命中词**：把敏感词写进日志，等于给日志库
        # 造了一份敏感词副本，审计与合规都成了笑话。
        logger.info(
            "提示词被敏感词过滤拦下：分数 %.3f，位置 %d",
            verdict.score,
            verdict.position,
        )
        raise SensitiveContentError(
            "内容包含不被允许的请求，请调整措辞后重试",
            data={"score": verdict.score, "excerpt": verdict.excerpt},
        )

    conv = await conversation_repo.get_for_user(
        db, conversation_id, user.tenant_id, user.user_id
    )
    if conv is None:
        raise NotFoundError(f"会话不存在：{conversation_id}")

    # 快路径：已有进行中的 run 直接 409，不白建一条 run 记录。真正的并发
    # 裁决在下方的原子占位（claim_active_run）——这一读只是友好提示，
    # 不能依赖它（SQLite 无行锁；快照也可能早于并发请求的提交）。
    active = await run_repo.get_active_by_conversation(db, conversation_id)
    if active is not None:
        raise ConflictError(
            f"该会话已有进行中的 run（id={active.id}，status={active.status}）"
        )

    wf = await workflow_repo.get_by_id(db, conv.workflow_id)
    if wf is None or not wf.enabled:
        raise ConflictError("会话绑定的 Workflow 不存在或已停用")

    try:
        run = await run_repo.create(
            db,
            conversation_id=conversation_id,
            workflow_id=conv.workflow_id,
            status=RunStatus.PENDING.value,
        )
        # 原子守卫（审查 M1）：条件 UPDATE 抢占 active_run_id。抢不到说明并发
        # 请求刚建了 run 并提交，回滚本请求（连 run 一起撤掉）并 409。
        claimed = await conversation_repo.claim_active_run(
            db, conversation_id, user.tenant_id, user.user_id, run.id
        )
        if not claimed:
            await db.rollback()
            active = await run_repo.get_active_by_conversation(db, conversation_id)
            detail = (
                f"（id={active.id}，status={active.status}）" if active else ""
            )
            raise ConflictError(f"该会话已有进行中的 run{detail}")
        await message_repo.add(
            db,
            conversation_id=conversation_id,
            run_id=run.id,
            agent_code=None,
            role=MessageRole.USER.value,
            content=payload.content,
            status=MessageStatus.DONE.value,
        )
        await db.commit()
    except OperationalError as exc:
        await db.rollback()
        if _is_sqlite_locked(exc):
            raise ConflictError("该会话正在并发写入，请稍后重试") from exc
        raise

    # 提交后再起后台任务：此时 run.id 已确定，且不与请求事务耦合
    get_orchestrator().spawn(run.id)

    return SendMessageOut(
        run_id=run.id,
        stream_url=f"/api/runs/{run.id}/stream",
        conversation_id=conversation_id,
        status=run.status,
    )
