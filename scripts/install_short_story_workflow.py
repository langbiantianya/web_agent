#!/usr/bin/env python3
"""安装「短篇小说创作」多智能体工作流（V4.29）。

这条工作流把「短篇小说」拆成四个智能体 + 一道人工确认闸门，并在审校与写作
之间加了条件环（V4.37）：

    设定师（世界观 / 人物关系 / 剧情逻辑）
        → 审批节点（用户确认；驳回按意见打回设定师，最多 3 轮）
        → 作家（初稿 / 按审校意见修改稿）
        ↔ 审校（只给「结论：通过 / 不通过」+ 修改意见，不重写全文）
        → 定稿（落实审校意见，输出干净正文；审校通过或到 3 轮上限后执行）
        → 排版智能体（调 skill_read / skill_exec 跑排版技能，输出 Markdown 文件）

管理端「新建工作流」里也有同名模板（``short_story``）可当骨架；本脚本装的
是**四个专用智能体**的完整实例，其中排版智能体绑定了标准技能
``short-story-typesetter``（见 ``scripts/skills/short-story-typesetter``）。

全部走管理面 HTTP API，可重复执行（幂等）：技能 → 智能体 → 工作流 → 入口绑定。

用法::

    python scripts/install_short_story_workflow.py \
        --admin-url http://127.0.0.1:8001 \
        --password <平台超级管理员密码> \
        [--llm-endpoint qwen3_8_flash] [--model qwen3.8-flash] \
        [--overwrite-skill]

密码也可以放环境变量 ``ADMIN_PASSWORD``，避免留在命令行历史里。
"""

from __future__ import annotations

import argparse
import asyncio
import io
import os
import sys
import zipfile
from pathlib import Path
from typing import Any

import httpx

from app.core.workflow_templates import (
    SHORT_STORY_APPROVAL_PROMPT,
    SHORT_STORY_ROLE_PROMPTS,
)

#: 排版技能的 code（= SKILL.md frontmatter 的 ``name``，规范要求等于目录名）。
SKILL_CODE = "short-story-typesetter"
#: 技能目录：标准 Agent Skills 目录包（``<name>/SKILL.md`` + ``scripts/``）。
SKILL_DIR = Path(__file__).resolve().parent / "skills" / SKILL_CODE

#: 四个专用智能体：角色 → Agent code。
AGENT_CODES: dict[str, str] = {
    "worldbuild": "short-story-worldbuilder",
    "write": "short-story-writer",
    "review": "short-story-reviewer",
    "format": "short-story-typesetter",
}

#: 工作流 code：客户端 ``POST /api/conversations {"workflow_code": ...}`` 用它。
WORKFLOW_CODE = "short_story"
WORKFLOW_NAME = "短篇小说创作"
WORKFLOW_DESCRIPTION = (
    "设定（世界观 / 人物关系 / 剧情逻辑）→ 用户确认 → 写作 ↔ 审校"
    "（不通过打回重写，最多 3 轮）→ 定稿 → 排版智能体调用技能输出 Markdown 文件"
)
#: 入口智能体：把 ``workflow_code`` 绑到 WORKFLOW_CODE，客户端可按 agent_code 进入。
ENTRY_AGENT_CODE = AGENT_CODES["worldbuild"]

#: 节点共用的输入模板：每个节点都能看到用户提示词与全部上游产出（按
#: ``## <outputKey>`` 分节，见 ``WorkflowDefinition.render_input``）。
INPUT_TEMPLATE = "用户问题：\n{{user_input}}\n\n上游结果：\n{{upstream}}"

#: 排版智能体在通用「排版」角色提示词之外，再点明自己绑定的技能怎么用。
_TYPESET_AGENT_EXTRA = (
    "\n本智能体已绑定技能 short-story-typesetter：先调用 skill_read 读取 "
    "short-story-typesetter 的说明，再按说明调用 skill_exec 执行 "
    "scripts/format_markdown.py，把 ## final_story 的定稿正文全文通过 stdin 传入"
    "（正文第一行是 # 标题时用它作为文件标题；需要目录时加 --toc）；"
    "最后把脚本 stdout 里的 Markdown 全文原样作为最终回答输出。"
)


class AdminApiError(RuntimeError):
    """管理面接口返回了非预期状态（登录失败 / 校验失败 / 权限不足）。"""


def skill_zip_bytes(skill_dir: Path = SKILL_DIR) -> bytes:
    """把技能目录打成标准目录包 zip（``<name>/SKILL.md`` + scripts/ 等资源）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(skill_dir.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(skill_dir).as_posix()
            zf.writestr(f"{SKILL_CODE}/{relative}", path.read_bytes())
    return buf.getvalue()


def agent_specs(endpoint_code: str, model: str) -> list[dict[str, Any]]:
    """四个专用智能体的期望配置（``/admin/api/agents`` 的 JSON 形状）。

    模型参数按角色给：设定师 0.8 偏发散、作家 0.9、审校 0.4 偏保守、排版 0.1
    只做搬运。排版智能体绑 ``skill_read`` + ``skill_exec`` 与排版技能，
    ``maxToolRounds`` 留 8 轮（读说明 → 跑脚本 → 汇总，足够有余）。
    """
    return [
        {
            "code": AGENT_CODES["worldbuild"],
            "name": "短篇小说 · 设定师",
            "description": "根据用户提示词补全世界观、人物关系与剧情逻辑，等用户确认后再写作。",
            "systemPrompt": SHORT_STORY_ROLE_PROMPTS["worldbuild"],
            "llmEndpointCode": endpoint_code,
            "model": model,
            "temperature": 0.8,
            "maxTokens": 2048,
            "skillMode": "progressive",
            "tools": [],
            "skills": [],
            "enabled": True,
        },
        {
            "code": AGENT_CODES["write"],
            "name": "短篇小说 · 作家",
            "description": "依据已确认的设定与审批意见写出完整的短篇小说初稿。",
            "systemPrompt": SHORT_STORY_ROLE_PROMPTS["write"],
            "llmEndpointCode": endpoint_code,
            "model": model,
            "temperature": 0.9,
            "maxTokens": 4096,
            "skillMode": "progressive",
            "tools": [],
            "skills": [],
            "enabled": True,
        },
        {
            "code": AGENT_CODES["review"],
            "name": "短篇小说 · 审校",
            "description": "对照设定审查初稿并直接改出审校后的完整定稿。",
            "systemPrompt": SHORT_STORY_ROLE_PROMPTS["review"],
            "llmEndpointCode": endpoint_code,
            "model": model,
            "temperature": 0.4,
            "maxTokens": 4096,
            "skillMode": "progressive",
            "tools": [],
            "skills": [],
            "enabled": True,
        },
        {
            "code": AGENT_CODES["format"],
            "name": "短篇小说 · 排版",
            "description": "调用排版技能把审校定稿排版成规范的 Markdown 文件。",
            "systemPrompt": SHORT_STORY_ROLE_PROMPTS["format"] + _TYPESET_AGENT_EXTRA,
            "llmEndpointCode": endpoint_code,
            "model": model,
            "temperature": 0.1,
            "maxTokens": 4096,
            "skillMode": "progressive",
            "maxToolRounds": 8,
            "tools": ["skill_read", "skill_exec"],
            "skills": [SKILL_CODE],
            "enabled": True,
        },
    ]


def workflow_definition() -> dict[str, Any]:
    """短篇小说工作流的图定义（V4.37）：设定 → 确认 → 写作 ↔ 审校 → 定稿 → 排版。

    审校只输出「结论：通过 / 不通过」与修改意见：
    - 不通过且未到第 3 轮 → 回到作家，带着意见重写初稿；
    - 通过或已到第 3 轮 → 定稿节点（复用审校智能体 + 节点级 prompt 覆盖）
      产出干净正文，再交给排版智能体调用技能。
    """
    return {
        "entry": "worldbuild",
        "nodes": [
            {
                "id": "worldbuild",
                "type": "agent",
                "label": "世界观与剧情设定",
                "agentCode": AGENT_CODES["worldbuild"],
                "outputKey": "setting",
            },
            {
                "id": "confirm",
                "type": "approval",
                "label": "确认设定",
                "prompt": SHORT_STORY_APPROVAL_PROMPT,
                "outputKey": "confirm",
                "requiredApprovals": 1,
                "approvalTimeoutAction": "reject",
                # V4.33：驳回不再终止创作，而是带着驳回意见打回设定节点重做。
                "rejectTarget": "worldbuild",
            },
            {
                "id": "write",
                "type": "agent",
                "label": "写作初稿 / 修改稿",
                "agentCode": AGENT_CODES["write"],
                "outputKey": "draft",
            },
            {
                "id": "review",
                "type": "agent",
                "label": "审校（通过 / 退回修改）",
                "agentCode": AGENT_CODES["review"],
                "outputKey": "review",
            },
            {
                "id": "finalize",
                "type": "agent",
                "label": "定稿",
                "agentCode": AGENT_CODES["review"],
                "outputKey": "final_story",
                "agentOverrides": {
                    "systemPromptMode": "replace",
                    "systemPrompt": SHORT_STORY_ROLE_PROMPTS["finalize"],
                },
            },
            {
                "id": "format",
                "type": "agent",
                "label": "排版输出 Markdown",
                "agentCode": AGENT_CODES["format"],
                "outputKey": "markdown",
            },
        ],
        "edges": [
            {"from": "worldbuild", "to": "confirm"},
            {"from": "confirm", "to": "write"},
            {"from": "write", "to": "review"},
            {
                "from": "review",
                "to": "write",
                "when": (
                    'contains(upstream.review, "结论：不通过") '
                    "and visits.review < 3"
                ),
            },
            {
                "from": "review",
                "to": "finalize",
                "when": (
                    'not contains(upstream.review, "结论：不通过") '
                    "or visits.review >= 3"
                ),
            },
            {"from": "finalize", "to": "format"},
        ],
        "maxLoops": 3,
        "inputTemplate": INPUT_TEMPLATE,
    }


class AdminClient:
    """管理面 JSON API 的薄客户端：登录拿 CSRF、带令牌读写、把错误体带出来。"""

    def __init__(self, client: httpx.AsyncClient, *, base_url: str = "") -> None:
        """包住一个 httpx 异步客户端（测试里可以换成 ASGI 传输）。"""
        self._client = client
        self._base_url = (base_url or str(client.base_url)).rstrip("/")

    async def login(self, username: str, password: str) -> None:
        """用平台超级管理员账号登录，并把 CSRF 令牌放进请求头。"""
        response = await self._client.post(
            "/admin/login/super-admin",
            data={"username": username, "password": password},
            headers={
                "Origin": self._base_url,
                "Referer": f"{self._base_url}/admin/login",
            },
        )
        if response.status_code not in (200, 303):
            raise AdminApiError(
                f"登录失败：HTTP {response.status_code} {response.text[:200]}"
            )
        self.adopt_session()

    def adopt_session(self) -> None:
        """复用调用方已经登录好的会话（从 Cookie 里取 CSRF 放进请求头）。"""
        for cookie in self._client.cookies.jar:
            if cookie.name.endswith(("super_admin_csrf", "admin_csrf")):
                self._client.headers["X-CSRF-Token"] = cookie.value
                self._client.headers["Origin"] = self._base_url
                self._client.headers["Referer"] = f"{self._base_url}/admin/"
                return
        raise AdminApiError("当前会话里没有 CSRF Cookie，无法调用写接口")

    async def get_optional(self, path: str) -> dict[str, Any] | None:
        """GET；404 返回 ``None``（资源还不存在），其它非 2xx 抛错。"""
        response = await self._client.get(path)
        if response.status_code == 404:
            return None
        self._ensure_ok(response, "GET", path)
        return response.json()

    async def send_json(self, method: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        """发 JSON 写请求；非 2xx 把服务端的错误体（含 fieldErrors）带出来。"""
        response = await self._client.request(method, path, json=payload)
        self._ensure_ok(response, method, path)
        return response.json()

    async def post_multipart(
        self,
        path: str,
        *,
        files: dict[str, Any],
        data: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """发 multipart 上传（技能包导入用）。"""
        response = await self._client.post(path, files=files, data=data)
        self._ensure_ok(response, "POST", path)
        return response.json()

    @staticmethod
    def _ensure_ok(response: httpx.Response, method: str, path: str) -> None:
        """2xx 之外一律抛 :class:`AdminApiError`，并带上服务端错误体。"""
        if 200 <= response.status_code < 300:
            return
        raise AdminApiError(
            f"{method} {path} 失败：HTTP {response.status_code} {response.text[:500]}"
        )


async def ensure_skill(api: AdminClient, *, overwrite: bool = False) -> dict[str, Any]:
    """确保排版技能已导入、已发布并启用；返回技能详情。"""
    detail = await api.get_optional(f"/admin/api/skills/{SKILL_CODE}")
    if detail is None or overwrite:
        blob = skill_zip_bytes()
        imported = await api.post_multipart(
            "/admin/api/skills/import",
            files={"file": (f"{SKILL_CODE}.zip", blob, "application/zip")},
            data={"overwrite": "1"} if detail is not None else None,
        )
        item = imported["item"]
        print(f"  ✓ 技能 {SKILL_CODE} 已{'覆盖导入' if detail is not None else '导入'}")
    else:
        item = detail["item"]
        print(f"  · 技能 {SKILL_CODE} 已存在")
    if item.get("status") != "published" or not item.get("enabled"):
        # 刚导入的技能是「草稿 + 停用」：发布并启用后才允许绑给智能体。
        updated = await api.send_json(
            "PUT",
            f"/admin/api/skills/{SKILL_CODE}",
            {
                "description": item.get("description") or "",
                "license": item.get("license") or "",
                "compatibility": item.get("compatibility") or "",
                "allowedTools": item.get("allowedTools") or [],
                "body": item.get("body") or "",
                "status": "published",
                "enabled": True,
            },
        )
        item = updated["item"]
        print(f"  ✓ 技能 {SKILL_CODE} 已发布并启用")
    return item


async def ensure_agents(api: AdminClient, *, endpoint_code: str, model: str) -> None:
    """确保四个专用智能体存在、启用，并与期望配置一致。"""
    for spec in agent_specs(endpoint_code, model):
        code = spec["code"]
        existing = await api.get_optional(f"/admin/api/agents/{code}")
        if existing is None:
            await api.send_json("POST", "/admin/api/agents", spec)
            print(f"  ✓ 智能体 {code} 已创建")
        else:
            payload = {key: value for key, value in spec.items() if key != "code"}
            await api.send_json("PUT", f"/admin/api/agents/{code}", payload)
            print(f"  ✓ 智能体 {code} 已更新")


async def ensure_workflow(api: AdminClient) -> None:
    """确保短篇小说工作流存在、启用，且图定义是最新版。"""
    payload = {
        "name": WORKFLOW_NAME,
        "description": WORKFLOW_DESCRIPTION,
        "definition": workflow_definition(),
        "enabled": True,
    }
    existing = await api.get_optional(f"/admin/api/workflows/{WORKFLOW_CODE}")
    if existing is None:
        await api.send_json(
            "POST", "/admin/api/workflows", {"code": WORKFLOW_CODE, **payload}
        )
        print(f"  ✓ 工作流 {WORKFLOW_CODE} 已创建")
    else:
        await api.send_json("PUT", f"/admin/api/workflows/{WORKFLOW_CODE}", payload)
        print(f"  ✓ 工作流 {WORKFLOW_CODE} 已更新")


async def bind_entry_agent(api: AdminClient) -> None:
    """把入口智能体的默认编排绑到短篇小说工作流上。"""
    result = await api.send_json(
        "PUT",
        f"/admin/api/agents/{ENTRY_AGENT_CODE}",
        {"workflowCode": WORKFLOW_CODE},
    )
    if result["item"].get("workflowCode") != WORKFLOW_CODE:
        raise AdminApiError("入口智能体绑定工作流失败")
    print(f"  ✓ 入口智能体 {ENTRY_AGENT_CODE} 已绑定编排 {WORKFLOW_CODE}")


async def pick_endpoint(api: AdminClient, wanted: str) -> tuple[str, str]:
    """选一个启用的模型配置，返回 ``(endpoint_code, model)``。

    给了 ``wanted`` 就按 code 精确找；否则取接口返回的第一个启用且配了
    ``model`` 的（列表默认按优先级排序）。
    """
    payload = await api.get_optional("/admin/api/llm") or {"items": []}
    items = payload.get("items") or []
    if wanted:
        chosen = next((item for item in items if item.get("code") == wanted), None)
        if chosen is None:
            raise AdminApiError(f"模型配置不存在：{wanted}")
        if not chosen.get("enabled"):
            raise AdminApiError(f"模型配置已停用：{wanted}")
        model = str(chosen.get("model") or "").strip()
        if not model:
            raise AdminApiError(f"模型配置 {wanted} 没有填 model")
        return str(chosen["code"]), model
    enabled = [
        item
        for item in items
        if item.get("enabled") and str(item.get("model") or "").strip()
    ]
    if not enabled:
        raise AdminApiError(
            "没有启用的模型配置（llm_endpoint）：先在管理端「模型配置」里添加一个"
        )
    return str(enabled[0]["code"]), str(enabled[0]["model"]).strip()


async def install(
    api: AdminClient,
    *,
    endpoint_code: str,
    model: str,
    overwrite_skill: bool = False,
) -> dict[str, Any]:
    """幂等安装整套短篇小说工作流（技能 → 智能体 → 工作流 → 入口绑定）。"""
    await ensure_skill(api, overwrite=overwrite_skill)
    await ensure_agents(api, endpoint_code=endpoint_code, model=model)
    await ensure_workflow(api)
    await bind_entry_agent(api)
    return {
        "skill": SKILL_CODE,
        "agents": list(AGENT_CODES.values()),
        "workflow": WORKFLOW_CODE,
        "entryAgent": ENTRY_AGENT_CODE,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="安装「短篇小说创作」多智能体工作流（可重复执行）。",
    )
    parser.add_argument(
        "--admin-url",
        default=os.environ.get("ADMIN_URL", "http://127.0.0.1:8001"),
    )
    parser.add_argument(
        "--username", default=os.environ.get("ADMIN_USERNAME", "superAdmin")
    )
    parser.add_argument("--password", default=os.environ.get("ADMIN_PASSWORD", ""))
    parser.add_argument(
        "--llm-endpoint", default="", help="模型配置 code；默认取第一个启用的"
    )
    parser.add_argument(
        "--model", default="", help="模型 ID；默认用模型配置里的 model"
    )
    parser.add_argument(
        "--overwrite-skill",
        action="store_true",
        help="强制覆盖重新导入排版技能（会多一条修订快照）",
    )
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> int:
    """命令行主流程：登录 → 选模型配置 → 安装 → 打印结果。"""
    if not args.password:
        print("缺少 --password（或环境变量 ADMIN_PASSWORD）", file=sys.stderr)
        return 2
    base_url = args.admin_url.rstrip("/")
    async with httpx.AsyncClient(
        base_url=base_url, timeout=60.0, follow_redirects=False
    ) as client:
        api = AdminClient(client, base_url=base_url)
        await api.login(args.username, args.password)
        print(f"✓ 已登录 {base_url}")
        endpoint_code, model = await pick_endpoint(api, args.llm_endpoint)
        if args.model.strip():
            model = args.model.strip()
        print(f"· 模型配置 {endpoint_code} / 模型 {model}")
        result = await install(
            api,
            endpoint_code=endpoint_code,
            model=model,
            overwrite_skill=bool(args.overwrite_skill),
        )
    print("\n✅ 短篇小说工作流已就绪：")
    print(f"   技能     ：{result['skill']}")
    print(f"   智能体   ：{', '.join(result['agents'])}")
    print(f"   工作流   ：{result['workflow']}（客户端按 workflow_code 或入口智能体进入）")
    print(f"   入口智能体：{result['entryAgent']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """同步入口。"""
    return asyncio.run(run(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
