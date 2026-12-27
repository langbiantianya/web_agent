"""普通登录用户可读取的 Workflow/Agent 目录。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import CurrentUserDep, DbSession
from app.repo.agent_repo import agent_repo
from app.repo.workflow_repo import workflow_repo

router = APIRouter(prefix="/api/catalog", tags=["catalog"])

#: 单页条数上限。默认值保持 500（与旧行为一致）；超过 500 条时调用方通过
#: ``limit`` / ``offset`` 翻页，并由响应的 ``pagination`` 判断是否还有更多
#: （审查 M8：以前固定截断 500 条且没有任何提示，后面的条目会静默消失）。
DEFAULT_LIMIT = 500
MAX_LIMIT = 500


@router.get("")
async def catalog(
    db: DbSession,
    user: CurrentUserDep,
    limit: int = Query(
        DEFAULT_LIMIT,
        ge=1,
        le=MAX_LIMIT,
        description="每类目录返回的最大条数（1–500）",
    ),
    offset: int = Query(0, ge=0, description="跳过前多少条"),
) -> dict:
    """返回创建会话所需的公开摘要，不暴露提示词或凭据。

    目录是**租户内**的：Agent 表带 ``tenant_id``，不按租户过滤等于把别的租户
    的 Agent code / 名称 / 模型回显给任意登录用户，拿到 code 就能拿它建会话
    （V4.24 修）。工作流表本身没有租户列，天然全局，不受影响。

    分页（审查 M8）：``limit`` / ``offset`` 同时作用于 workflows 与 agents 两个
    列表；响应里的 ``pagination`` 给出各自总数与 ``has_more_*``，截断不再是
    静默的。默认 ``limit=500`` 与旧调用方行为一致，属于向后兼容的对外契约
    增量（新增可选查询参数与响应字段）。
    """
    tenant_id = user.tenant_id
    total_workflows = await workflow_repo.count(db)
    total_agents = await agent_repo.count(db, tenant_id=tenant_id)
    workflows = await workflow_repo.list(
        db, only_enabled=False, limit=limit, offset=offset
    )
    agents = await agent_repo.list(
        db, only_enabled=False, limit=limit, offset=offset, tenant_id=tenant_id
    )
    return {
        "workflows": [
            {
                "code": row.code,
                "name": row.name,
                "enabled": bool(row.enabled),
                "nodes": [
                    node.get("id")
                    for node in (row.definition or {}).get("nodes", [])
                    if isinstance(node, dict) and node.get("id")
                ],
            }
            for row in workflows
        ],
        "agents": [
            {
                "code": row.code,
                "name": row.name,
                "model": row.model,
                "enabled": bool(row.enabled),
                # 编排工作流（V4.14）：非空表示这个智能体能作为会话入口——
                # 客户端拿它的 agent_code 建会话，实际跑的是这条工作流。
                "workflow_code": row.workflow_code or "",
            }
            for row in agents
        ],
        "pagination": {
            "limit": limit,
            "offset": offset,
            "total_workflows": total_workflows,
            "total_agents": total_agents,
            "has_more_workflows": offset + len(workflows) < total_workflows,
            "has_more_agents": offset + len(agents) < total_agents,
        },
    }
