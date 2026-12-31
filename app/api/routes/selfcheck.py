"""运行时链路自检：把「模型端点 → 智能体 → 技能 → MCP → 工作流」摊开。

客户端控制台以前只能看到 Agent 与工作流两个列表（``/api/catalog``），技能、
MCP 服务器与 LLM 端点这几段链路是**看不见**的——于是「为什么这个 Agent 不
调工具」「为什么工作流卡住」这类问题只能靠猜。

这个接口把链路的每一段都列出来，并给出**逐段的通过/失败判定**：

- ``llm`` —— Agent 绑定的端点存在、启用、有密钥、模型名非空；
- ``skill`` —— 绑定的技能存在、启用、已发布；
- ``mcp`` —— 绑定的 MCP 工具在工具快照里，且它的服务器是启用的；
- ``graph`` —— 工作流图结构合法（复用与保存期同一份规则）。

**只读**，且只回显「够判断问题」的信息：端点地址只给主机名（不给路径与
凭据），技能与工具只给 code 与名字，不回显正文与参数。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter

from app.api.deps import CurrentUserDep, DbSession
from app.config.settings import settings
from app.core.mcp.naming import is_mcp_name
from app.core.studio import get_studio_client
from app.core.workflow_def import collect_graph_issues
from app.repo.agent_repo import agent_repo
from app.repo.llm_endpoint_repo import llm_endpoint_repo
from app.repo.mcp_repo import mcp_server_repo, mcp_tool_repo
from app.repo.skill_repo import skill_repo
from app.repo.workflow_repo import workflow_repo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/selfcheck", tags=["selfcheck"])

PASS = "pass"
FAIL = "fail"
WARN = "warn"


def _host(base_url: str) -> str:
    """只取地址的主机名。

    端点地址是部署信息：路径里可能有内部标识，凭据可能写在 userinfo 里。
    判断「配的是哪个服务商」只需要主机名。

    Args:
        base_url: 端点地址。

    Returns:
        主机名；解析不出来时原样返回（由前端显示）。
    """
    try:
        parsed = urlsplit(base_url or "")
    except ValueError:
        return base_url or ""
    return parsed.hostname or base_url or ""


def _stage(key: str, label: str, status: str, detail: str) -> dict[str, Any]:
    """构造一个阶段判定。

    Args:
        key: 阶段标识。
        label: 阶段名。
        status: 通过/失败/提醒。
        detail: 说明。

    Returns:
        阶段字典。
    """
    return {"key": key, "label": label, "status": status, "detail": detail}


async def _studio_section(db, skill_rows) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """查 studio（脚本执行服务）的状态，以及哪些技能带脚本。

    studio 是**独立容器**：没有凭据、只读根文件系统、禁出网（§22.8.1）。
    技能里的脚本由它执行，脚本正文随请求发过去——studio 不认识技能业务。

    Args:
        db: 数据库会话。
        skill_rows: 技能行（用来数脚本资源）。

    Returns:
        ``(studio 字典, 逐段判定)``。
    """
    configured = bool((settings.studio_exec_addr or "").strip())
    client = get_studio_client()
    health = None
    if client is not None:
        try:
            health = await client.health(timeout=3.0)
        except Exception as exc:  # noqa: BLE001 —— 自检不该因为 studio 挂了就 500
            logger.warning("studio 健康检查失败：%s", exc)

    script_skills: list[dict[str, Any]] = []
    for row in skill_rows:
        resources = await skill_repo.list_resources(db, row.id)
        scripts = [
            str(r.path)
            for r in resources
            if str(r.path or "").startswith("scripts/")
        ]
        if scripts:
            script_skills.append({"code": row.code, "scripts": scripts})

    studio = {
        "configured": configured,
        "addr": settings.studio_exec_addr or "",
        "ready": bool(health.ready) if health is not None else False,
        "version": health.version if health is not None else "",
        "languages": list(health.languages) if health is not None else [],
        "profiles": [p.name for p in health.profiles] if health is not None else [],
        "script_skills": script_skills,
    }

    stages: list[dict[str, Any]] = []
    if not configured:
        stages.append(
            _stage(
                "studio",
                "Studio 脚本执行服务",
                WARN,
                "未配置 STUDIO_EXEC_ADDR：技能脚本不能执行（skill_exec 工具不注册）",
            )
        )
    elif health is None:
        stages.append(
            _stage(
                "studio",
                "Studio 脚本执行服务",
                FAIL,
                f"连不上 studio（{settings.studio_exec_addr}）",
            )
        )
    elif not health.ready:
        stages.append(
            _stage(
                "studio",
                "Studio 脚本执行服务",
                FAIL,
                f"studio 未就绪（版本 {health.version}）",
            )
        )
    else:
        stages.append(
            _stage(
                "studio",
                "Studio 脚本执行服务",
                PASS,
                f"已就绪，版本 {health.version}，运行时 "
                f"{'/'.join(health.languages)}，档位 "
                f"{'/'.join(p.name for p in health.profiles) or health.profile}",
            )
        )

    if script_skills:
        total = sum(len(s["scripts"]) for s in script_skills)
        stages.append(
            _stage(
                "studio:scripts",
                "技能脚本资源",
                PASS,
                f"{len(script_skills)} 个技能带脚本，共 {total} 个："
                + "、".join(
                    f"{s['code']}（{len(s['scripts'])}）" for s in script_skills
                ),
            )
        )
    else:
        stages.append(
            _stage(
                "studio:scripts",
                "技能脚本资源",
                WARN,
                "没有任何技能带 scripts/ 下的脚本：studio 通了也没东西可跑",
            )
        )

    return studio, stages


async def _selfcheck_payload(db) -> dict[str, Any]:
    """汇总链路自检数据。

    Args:
        db: 数据库会话。

    Returns:
        自检报告。
    """
    llm_rows = await llm_endpoint_repo.list(db, limit=500)
    agent_rows = await agent_repo.list(db, limit=500)
    skill_rows = await skill_repo.list(db, limit=500)
    server_rows = await mcp_server_repo.list(db, limit=500)
    workflow_rows = await workflow_repo.list(db, limit=500)

    llm_by_code = {row.code: row for row in llm_rows}
    skill_by_code = {row.code: row for row in skill_rows}
    server_by_code = {row.code: row for row in server_rows}
    agent_by_code = {row.code: row for row in agent_rows}

    # MCP 工具快照：限定名 → 工具行。限定名本身带服务器 code，能定位到服务器。
    tool_names: set[str] = set()
    tool_owner: dict[str, str] = {}
    for server in server_rows:
        for tool in await mcp_tool_repo.list_by_server(db, server.id):
            tool_names.add(tool.qualified_name)
            tool_owner[tool.qualified_name] = server.code

    llm_out = [
        {
            "code": row.code,
            "name": row.name,
            "host": _host(row.base_url),
            "model": row.model,
            "priority": row.priority,
            "enabled": bool(row.enabled),
            "key_configured": bool(row.api_key_cipher),
        }
        for row in llm_rows
    ]

    agent_out = []
    for row in agent_rows:
        endpoint = llm_by_code.get(row.llm_endpoint_code or "")
        agent_out.append(
            {
                "code": row.code,
                "name": row.name,
                "model": row.model,
                "llm_endpoint_code": row.llm_endpoint_code,
                "llm_ready": bool(
                    endpoint is not None
                    and endpoint.enabled
                    and endpoint.api_key_cipher
                    and endpoint.model
                ),
                "skills": list(row.skills or []),
                "tools": list(row.tools or []),
                "enabled": bool(row.enabled),
            }
        )

    skill_out = [
        {
            "code": row.code,
            "name": row.name,
            "version": row.version,
            "status": row.status,
            "enabled": bool(row.enabled),
            "chars": len(row.body or ""),
        }
        for row in skill_rows
    ]

    mcp_out = []
    for server in server_rows:
        tools = await mcp_tool_repo.list_by_server(db, server.id)
        mcp_out.append(
            {
                "code": server.code,
                "name": server.name,
                "transport": server.transport,
                "enabled": bool(server.enabled),
                "tool_count": len(tools),
                "tools": [tool.qualified_name for tool in tools],
            }
        )

    chains: list[dict[str, Any]] = []
    for wf in workflow_rows:
        definition = wf.definition or {}
        stages: list[dict[str, Any]] = []
        issues = collect_graph_issues(definition)
        stages.append(
            _stage(
                "graph",
                "工作流图结构",
                PASS if not issues else FAIL,
                "结构合法" if not issues else "；".join(i.message for i in issues[:3]),
            )
        )

        for node in definition.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            node_id = str(node.get("id") or "")
            node_type = str(node.get("type") or "agent")
            if node_type == "approval":
                stages.append(
                    _stage(
                        f"node:{node_id}",
                        f"节点 {node_id}",
                        PASS if node.get("prompt") else FAIL,
                        "人工审批节点，提示语已配置"
                        if node.get("prompt")
                        else "审批节点缺少提示语",
                    )
                )
                continue
            if node_type == "interact":
                # V4.33：用户交互节点——要有提问；关掉自由输入时还得有选项。
                has_prompt = bool(node.get("prompt"))
                options = (
                    node.get("options") if isinstance(node.get("options"), list) else []
                )
                allow_free = node.get("allowFreeText", True) is not False
                ok = has_prompt and (allow_free or bool(options))
                stages.append(
                    _stage(
                        f"node:{node_id}",
                        f"节点 {node_id}",
                        PASS if ok else FAIL,
                        "用户交互节点，提问与选项已配置"
                        if ok
                        else "交互节点缺少提问，或关闭了自由输入却没有选项",
                    )
                )
                continue
            if node_type == "parallel":
                # V4.34：并行节点（分叉 / 汇聚网关），不调模型、不需要 agentCode；
                # 连线形状（至少分叉或汇聚）已由上面的图结构阶段校验。
                stages.append(
                    _stage(
                        f"node:{node_id}",
                        f"节点 {node_id}",
                        PASS,
                        "并行节点（并行分叉 / 汇聚），不调模型",
                    )
                )
                continue
            agent_code = str(node.get("agentCode") or "")
            agent = agent_by_code.get(agent_code)
            if agent is None:
                stages.append(
                    _stage(
                        f"node:{node_id}",
                        f"节点 {node_id}",
                        FAIL,
                        f"引用的智能体「{agent_code}」不存在",
                    )
                )
                continue
            endpoint = llm_by_code.get(agent.llm_endpoint_code or "")
            llm_ok = bool(
                endpoint is not None
                and endpoint.enabled
                and endpoint.api_key_cipher
                and endpoint.model
            )
            stages.append(
                _stage(
                    f"node:{node_id}:llm",
                    f"节点 {node_id} · 模型端点",
                    PASS
                    if llm_ok
                    else FAIL,
                    f"{agent.llm_endpoint_code or '未绑定'} / {agent.model}"
                    if llm_ok
                    else "端点缺失、停用、无密钥或未选模型",
                )
            )

            skill_status = PASS
            skill_detail = "未绑定技能"
            if agent.skills:
                missing = [c for c in agent.skills if c not in skill_by_code]
                disabled = [
                    c
                    for c in agent.skills
                    if c in skill_by_code
                    and not (
                        skill_by_code[c].enabled
                        and skill_by_code[c].status == "published"
                    )
                ]
                if missing:
                    skill_status = FAIL
                    skill_detail = f"技能不存在：{'、'.join(missing)}"
                elif disabled:
                    skill_status = WARN
                    skill_detail = f"技能未启用或未发布：{'、'.join(disabled)}"
                else:
                    skill_detail = f"已绑定 {len(agent.skills)} 个技能"
            stages.append(
                _stage(
                    f"node:{node_id}:skill",
                    f"节点 {node_id} · 技能",
                    skill_status,
                    skill_detail,
                )
            )

            mcp_tools = [t for t in (agent.tools or []) if is_mcp_name(t)]
            if not mcp_tools:
                stages.append(
                    _stage(
                        f"node:{node_id}:mcp",
                        f"节点 {node_id} · MCP",
                        WARN,
                        "未绑定 MCP 工具",
                    )
                )
            else:
                unknown = [t for t in mcp_tools if t not in tool_names]
                off_server: list[str] = []
                for tool_name in mcp_tools:
                    if tool_name not in tool_names:
                        continue
                    owner = server_by_code.get(tool_owner.get(tool_name, ""))
                    if owner is None or not owner.enabled:
                        off_server.append(tool_name)
                if unknown:
                    stages.append(
                        _stage(
                            f"node:{node_id}:mcp",
                            f"节点 {node_id} · MCP",
                            FAIL,
                            f"工具未在目录中：{'、'.join(unknown[:3])}",
                        )
                    )
                elif off_server:
                    stages.append(
                        _stage(
                            f"node:{node_id}:mcp",
                            f"节点 {node_id} · MCP",
                            FAIL,
                            f"工具所属服务器已停用：{'、'.join(off_server[:3])}",
                        )
                    )
                else:
                    stages.append(
                        _stage(
                            f"node:{node_id}:mcp",
                            f"节点 {node_id} · MCP",
                            PASS,
                            f"可调用 {len(mcp_tools)} 个工具",
                        )
                    )

        failed = sum(1 for s in stages if s["status"] == FAIL)
        chains.append(
            {
                "workflow_code": wf.code,
                "workflow_name": wf.name,
                "enabled": bool(wf.enabled),
                "stages": stages,
                "passed": sum(1 for s in stages if s["status"] == PASS),
                "failed": failed,
            }
        )

    studio_out, studio_stages = await _studio_section(db, skill_rows)

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "llm_endpoints": llm_out,
        "agents": agent_out,
        "skills": skill_out,
        "mcp_servers": mcp_out,
        "workflows": [
            {
                "code": wf.code,
                "name": wf.name,
                "enabled": bool(wf.enabled),
                "nodes": [
                    {
                        "id": n.get("id"),
                        "type": n.get("type") or "agent",
                        "agent_code": n.get("agentCode") or "",
                    }
                    for n in (wf.definition or {}).get("nodes", [])
                    if isinstance(n, dict)
                ],
            }
            for wf in workflow_rows
        ],
        "chains": chains,
        "studio": studio_out,
        "studio_stages": studio_stages,
        "summary": {
            "llm_endpoints": len(llm_out),
            "agents": len(agent_out),
            "skills": len(skill_out),
            "mcp_servers": len(mcp_out),
            "workflows": len(workflow_rows),
            "failed_stages": sum(c["failed"] for c in chains),
            "studio_ready": bool(studio_out["ready"]),
            "ready": all(c["failed"] == 0 for c in chains) and bool(chains),
        },
    }


@router.get("")
async def get_selfcheck(db: DbSession, user: CurrentUserDep) -> dict[str, Any]:
    """返回运行时链路自检报告。

    Returns:
        自检报告（见模块 docstring）。
    """
    return await _selfcheck_payload(db)

