"""Agent 配置管理路由（设计文档 §8）。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import DbSession
from app.api.admin_deps import AgentReadDep, AgentWriteDep
from app.core.agent_context import build_agent_runtime_context
from app.core.skill_context import reset_current_skill_codes, set_current_skill_codes
from app.core.agent_response_format import (
    build_response_format_messages,
    normalize_response_format,
)
from app.core.crypto import encrypt
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.skill_names import SkillConfigError, known_skill_codes, normalize_skill_codes
from app.core.tool_policy import normalize_tool_policy
from app.core.tools import known_tool_names, normalize_tool_names
from app.repo.agent_repo import CLEAR, agent_repo
from app.repo.llm_endpoint_repo import llm_endpoint_repo
from app.repo.skill_repo import skill_repo
from app.repo.workflow_repo import workflow_repo
from app.schemas.agent import AgentCreate, AgentOut, AgentUpdate
from app.schemas.skill import SkillPromptPreviewOut

router = APIRouter(prefix="/api/agents", tags=["agents"])


async def _skill_code_sets(
    db, tenant_id: str = "default"
) -> tuple[set[str], set[str]]:
    """库里已存在的技能 code 集合与其中已启用的那部分。

    两个集合用途不同：

    - **全部存在的**：读路径用它把 Agent 上残留的失效绑定丢掉——技能被删掉之后，
      那个绑定就该消失，而不是继续显示一个指向空壳的名字；
    - **已启用的**：写路径用它校验——技能正文会进 prompt，而 prompt 就是模型的
      行为，绑一个停用中的技能等于绑了一条不会生效的指令。
    """
    rows = await skill_repo.list(db, limit=1000, tenant_id=tenant_id)
    all_codes = {s.code for s in rows}
    enabled = {s.code for s in rows if s.enabled}
    return all_codes, enabled


async def _known_mcp_names(db, tenant_id: str = "default") -> set[str]:
    """当前启用的 MCP 服务器上已发现的工具限定名集合。

    内置工具的名字在注册表里，是全集；MCP 工具的名字得从 ``mcp_tool`` 快照查
    ——服务器从没连过时快照是空的，于是保存期直接拒（§21.8）。
    """
    from app.repo.mcp_repo import mcp_tool_repo

    return await mcp_tool_repo.qualified_names(
        db, tenant_id=tenant_id, only_enabled=True
    )


def _to_out(
    agent, known_skills: set[str] | None = None, known_mcp: set[str] | None = None
) -> AgentOut:
    """ORM ``Agent`` → 对外响应模型（内部转换层，不直接暴露给调用方）。

    这一层同时是**密钥边界**：``api_key_cipher`` 绝不外泄，只暴露
    ``has_api_key`` 布尔位告诉前端「配没配过」；需要替换密钥走 PUT 覆盖，
    没有任何读接口能拿回明文。

    第二个易踩的坑：库表列大多可空，而 ``AgentOut`` 里 description / temperature /
    max_tokens / version 都是**必填非空**类型。这里统一兜默认值（空串 / 0.7 /
    2048 / 1），否则历史数据里一个 NULL 就能让整个列表接口 500。``enabled`` 在库
    里是 tinyint，也是在这里才转成 bool。

    Args:
        agent: ORM ``Agent`` 实例（来自 repo 查询）。
        known_skills: 库里已存在的技能 code 集合，用来过滤失效的绑定。
        known_mcp: 已发现的 MCP 工具限定名集合，用来过滤失效的绑定。

    Returns:
        ``AgentOut``。``tools`` 只保留**已注册**的工具名（V3.2）——读的时候
        宽容，脏数据不至于让整个列表接口 500；``extra_params`` 是 JSON 列，
        原样透传，不在此处做语义解释。
    """
    return AgentOut(
        id=agent.id,
        code=agent.code,
        name=agent.name,
        description=agent.description or "",
        system_prompt=agent.system_prompt,
        model=agent.model,
        llm_endpoint_code=agent.llm_endpoint_code,
        base_url=agent.base_url,
        temperature=float(agent.temperature or 0.7),
        max_tokens=agent.max_tokens or 2048,
        max_tool_rounds=agent.max_tool_rounds,
        skill_mode=agent.skill_mode or "eager",
        tools=known_tool_names(agent.tools, known_mcp),
        tool_policy=agent.tool_policy,
        skills=known_skill_codes(agent.skills, known_skills),
        response_format=normalize_response_format(agent.response_format),
        response_schema=agent.response_schema,
        extra_params=agent.extra_params,
        workflow_code=agent.workflow_code,
        enabled=bool(agent.enabled),
        version=agent.version or 1,
        has_api_key=bool(agent.api_key_cipher),
    )


@router.post("", response_model=AgentOut, status_code=201)
async def create_agent(
    payload: AgentCreate,
    db: DbSession,
    admin: AgentWriteDep,
) -> AgentOut:
    """创建 Agent。配置即数据——新增 Agent 无需改代码、无需发版。

    ``tools`` 存的是**工具名**，未注册的名字在这里就拒（400）——配置根本进不了
    库，也就不会有「模型能调、服务端执行不了」的工具。``skills`` 同理：绑一个
    库里没有或已停用的技能，在这里就拒。
    """
    # ``agent.code`` 是全局唯一键；先做全局冲突检查，避免另一个租户已占用
    # 同 code 时一直走到 INSERT 才抛数据库唯一约束异常。
    if await agent_repo.get_by_code(db, payload.code):
        raise ConflictError(f"Agent code 已存在：{payload.code}")
    if payload.llm_endpoint_code:
        endpoint = await llm_endpoint_repo.get_by_code(
            db, payload.llm_endpoint_code
        )
        if endpoint is None or not endpoint.enabled:
            raise BadRequestError("所选 LLM 连接不存在或已停用")
    if payload.workflow_code and await workflow_repo.get_by_code(
        db, payload.workflow_code
    ) is None:
        raise BadRequestError("所选编排工作流不存在")
    tenant_id = admin.tenant_id or "default"
    all_codes, enabled_codes = await _skill_code_sets(db, tenant_id)
    known_mcp = await _known_mcp_names(db, tenant_id)
    tools = normalize_tool_names(payload.tools, known_mcp)
    try:
        skills = normalize_skill_codes(payload.skills, enabled_codes)
    except SkillConfigError as exc:
        raise BadRequestError(str(exc)) from exc
    agent = await agent_repo.create(
        db,
        code=payload.code,
        tenant_id=tenant_id,
        name=payload.name,
        description=payload.description,
        system_prompt=payload.system_prompt,
        model=payload.model,
        llm_endpoint_code=payload.llm_endpoint_code,
        base_url=payload.base_url,
        api_key_cipher=encrypt(payload.api_key),
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
        max_tool_rounds=payload.max_tool_rounds,
        skill_mode=payload.skill_mode,
        tools=tools,
        tool_policy=normalize_tool_policy(
            payload.tool_policy, known_tools=set(tools or [])
        ),
        skills=skills,
        response_format=payload.response_format,
        response_schema=payload.response_schema,
        extra_params=payload.extra_params,
        workflow_code=payload.workflow_code or None,
        enabled=1 if payload.enabled else 0,
    )
    return _to_out(agent, all_codes, known_mcp)


@router.get("", response_model=list[AgentOut])
async def list_agents(
    db: DbSession,
    admin: AgentReadDep,
    only_enabled: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[AgentOut]:
    """Agent 配置列表。

    ``only_enabled=true`` 时只返回已启用的 Agent（Workflow 实际能引用的那些）。
    分页为 limit/offset（默认 100，上限 500），响应不含总数，需要展示总页数
    时请另走管理端统计。响应中只有 ``has_api_key``，不会回显密钥。
    """
    agents = await agent_repo.list(
        db,
        only_enabled=only_enabled,
        limit=limit,
        offset=offset,
        tenant_id=admin.tenant_id,
    )
    all_codes, _ = await _skill_code_sets(db, admin.tenant_id or "default")
    known_mcp = await _known_mcp_names(db, admin.tenant_id or "default")
    return [_to_out(a, all_codes, known_mcp) for a in agents]


@router.get("/{code}", response_model=AgentOut)
async def get_agent(
    code: str,
    db: DbSession,
    admin: AgentReadDep,
) -> AgentOut:
    """按 code 查询单个 Agent 配置，不存在返回 404。

    code 是业务主键（Workflow 节点引用它），不是自增 id。
    """
    agent = await agent_repo.get_by_code(db, code, admin.tenant_id)
    if agent is None:
        raise NotFoundError(f"Agent 不存在：{code}")
    all_codes, _ = await _skill_code_sets(db, admin.tenant_id or "default")
    known_mcp = await _known_mcp_names(db, admin.tenant_id or "default")
    return _to_out(agent, all_codes, known_mcp)


@router.put("/{code}", response_model=AgentOut)
async def update_agent(
    code: str,
    payload: AgentUpdate,
    db: DbSession,
    admin: AgentWriteDep,
) -> AgentOut:
    """更新 Agent：version+1，缓存键随之失效，下个 run 自动用新配置。

    ``tools`` 传了就校验（未注册的工具名 → 400），传 ``null`` 则清空工具。
    """
    fields = payload.model_dump(exclude_unset=True)
    if "api_key" in fields:
        fields["api_key_cipher"] = encrypt(fields.pop("api_key"))
    known_mcp = await _known_mcp_names(db, admin.tenant_id or "default")
    if "tools" in fields:
        fields["tools"] = normalize_tool_names(fields["tools"], known_mcp)
    if "tool_policy" in fields:
        existing = await agent_repo.get_by_code(db, code, admin.tenant_id)
        if existing is None:
            raise NotFoundError(f"Agent 不存在：{code}")
        effective_tools = (
            fields["tools"]
            if "tools" in fields
            else known_tool_names(existing.tools, known_mcp)
        )
        fields["tool_policy"] = normalize_tool_policy(
            fields["tool_policy"],
            known_tools=set(effective_tools or []),
        )
    if "skills" in fields:
        _, enabled_codes = await _skill_code_sets(db, admin.tenant_id or "default")
        try:
            normalized = normalize_skill_codes(fields["skills"], enabled_codes)
        except SkillConfigError as exc:
            raise BadRequestError(str(exc)) from exc
        # 显式传 null 或 [] 表示「解绑全部」。仓储层的约定是「值为 None 的键跳过」，
        # 所以这里用空列表表达「清空」——空列表不是 None，会被真的写进去。
        fields["skills"] = [] if normalized is None else normalized
    if "response_schema" in fields and fields["response_schema"] is None:
        # 显式传 null = 「清空结构要求」。仓储层把 None 当「不修改」，所以这里
        # 换成哨兵值，让它真的写 NULL。
        fields["response_schema"] = CLEAR
    if "workflow_code" in fields:
        workflow_code = str(fields["workflow_code"] or "").strip()
        if not workflow_code:
            # 显式传 null / 空串 = 「解绑编排」，同样要真的写 NULL。
            fields["workflow_code"] = CLEAR
        elif await workflow_repo.get_by_code(db, workflow_code) is None:
            raise BadRequestError("所选编排工作流不存在")
        else:
            fields["workflow_code"] = workflow_code
    if "enabled" in fields and fields["enabled"] is not None:
        fields["enabled"] = 1 if fields["enabled"] else 0
    if fields.get("llm_endpoint_code"):
        endpoint = await llm_endpoint_repo.get_by_code(
            db, fields["llm_endpoint_code"]
        )
        if endpoint is None or not endpoint.enabled:
            raise BadRequestError("所选 LLM 连接不存在或已停用")
    agent = await agent_repo.update(
        db,
        code,
        fields,
        bump_version=True,
        tenant_id=admin.tenant_id,
    )
    if agent is None:
        raise NotFoundError(f"Agent 不存在：{code}")
    all_codes, _ = await _skill_code_sets(db, admin.tenant_id or "default")
    return _to_out(agent, all_codes, known_mcp)


@router.get("/{code}/prompt-preview", response_model=SkillPromptPreviewOut)
async def preview_agent_prompt(
    code: str,
    db: DbSession,
    admin: AgentReadDep,
) -> SkillPromptPreviewOut:
    """生效提示词预览：system_prompt + 各技能正文，与实际发给模型的逐字一致。

    存在的意义是「后台看到的」必须等于「模型收到的」：技能正文是**独立的一条**
    system 消息（§22.6），如果它被拼进 ``system_prompt`` 字段，运营在这个
    接口里看到的内容就会和真正发出去的不一样。

    这里复用编排器**同一套**拼装逻辑（``Orchestrator._build_skill_plan``），
    而不是另写一遍——两处各写一遍的话，预览迟早会和实际发出去的不一致。
    """
    agent = await agent_repo.get_by_code(db, code, admin.tenant_id)
    if agent is None:
        raise NotFoundError(f"Agent 不存在：{code}")

    from app.core.orchestrator import get_orchestrator

    plan = await get_orchestrator()._build_skill_plan(agent)
    # progressive 模式下 skill_read 会自动进工具表；预览运行时上下文时也必须
    # 带上同一份技能白名单，否则「预览说没工具、运行时其实有」就不一致了。
    skill_token = set_current_skill_codes(set(plan.codes))
    try:
        runtime_context = build_agent_runtime_context(agent)
    finally:
        reset_current_skill_codes(skill_token)
    skills = await skill_repo.list_by_codes(
        db,
        known_skill_codes(agent.skills) or [],
        tenant_id=admin.tenant_id or "default",
    )
    by_code = {s.code: s for s in skills}
    return SkillPromptPreviewOut(
        agent_code=code,
        system_prompt=agent.system_prompt,
        skills=[
            {
                "code": c,
                "name": by_code[c].name if c in by_code else c,
                "version": by_code[c].version if c in by_code else 0,
                "enabled": bool(by_code[c].enabled) if c in by_code else False,
                "injected": c in plan.codes,
                "body": by_code[c].body if c in by_code else "",
            }
            for c in (known_skill_codes(agent.skills) or [])
        ],
        messages=[
            {"role": "system", "content": agent.system_prompt},
            *plan.messages,
            # 运行时上下文（V4.13）同样走编排器那一份实现；时间取「此刻」，
            # 即预览这一刻发出的内容。
            *runtime_context,
            # JSON 输出指令与编排器发出的**逐字一致**（同一份实现）。
            *build_response_format_messages(
                agent.response_format, agent.response_schema
            ),
        ],
        skipped=[{"code": c, "reason": r} for c, r in plan.skipped],
    )


@router.delete("/{code}", status_code=204)
async def delete_agent(
    code: str,
    db: DbSession,
    admin: AgentWriteDep,
) -> None:
    """删除 Agent。若已被 workflow 引用，建议改用 PUT enabled=false 停用。"""
    ok = await agent_repo.delete(db, code, tenant_id=admin.tenant_id)
    if not ok:
        raise NotFoundError(f"Agent 不存在：{code}")
