"""LLM 端点的探测 API：拉模型列表 + 一次最小对话（V4.10）。

原先是页面路由 ``POST /admin/llm/probe``（表单提交、返回 HTML 片段），
阶段 E 页面迁走后端点一起被删，``llm_probe`` 模块只剩测试在用。这里把它
补回成 JSON API，给 SvelteKit 的 `/admin/llm` 页用：

- ``mode=models`` —— 只列模型，填「模型」输入框的候选项；
- ``mode=test`` —— 先对所选模型发一次 ``max_tokens=16`` 的对话，再顺带
  列模型（列不到不影响「连接可用」的结论）。

两种模式都会真的用 ``base_url + api_key`` 出网，所以要求与写端点相同的
组件权限，并审计成功/失败结果（审计里不放 Key，也不放上游正文）。
"""

from __future__ import annotations

from typing import Any

from ludic.web import Request

from app.core.crypto import decrypt
from app.repo.llm_endpoint_repo import llm_endpoint_repo
from services.admin_web.api_support import (
    ApiError,
    api_route,
    authorize,
    json_response,
    read_json_body,
)
from services.admin_web.audit import audit_principal_action
from services.admin_web.common import json_response_no_store
from services.admin_web.llm_probe import LlmProbeError, fetch_models, probe_chat

PAGE_CODE = "llm"
COMPONENT_CODE = "llm_editor"


async def _resolve_target(db: Any, body: dict[str, Any]) -> tuple[str, str, str, str]:
    """解析探测目标：返回 (code, base_url, api_key, model)。

    编辑表单里的 API Key 是只写的：留空表示沿用库里已存密钥；``code`` 指向
    已存在的端点时，地址/模型/密钥缺省都从库里取。
    """
    code = str(body.get("code") or "").strip()
    base_url = str(body.get("baseUrl") or "").strip()
    model = str(body.get("model") or "").strip()
    api_key = str(body.get("apiKey") or "")
    if code:
        row = await llm_endpoint_repo.get_by_code(db, code)
        if row is None:
            raise ApiError("missing", "LLM 端点不存在", status_code=404)
        base_url = base_url or row.base_url
        model = model or (row.model or "")
        api_key = api_key or decrypt(row.api_key_cipher)
    if not base_url:
        raise ApiError(
            "invalid_input",
            "请填写 Base URL",
            status_code=400,
            field_errors={"baseUrl": "请填写 Base URL"},
        )
    return code, base_url, api_key, model


def register(app: Any) -> None:
    """把 LLM 探测的 JSON API 挂到 app 上。"""

    @app.post("/admin/api/llm/probe")
    @api_route
    async def api_llm_probe(request: Request):
        """拉取模型列表，或用最小对话验证端点配置是否可用。"""
        db, principal, _csrf = await authorize(
            request, page_code=PAGE_CODE, component_code=COMPONENT_CODE, write=True
        )
        try:
            body = await read_json_body(request)
            mode = "test" if str(body.get("mode") or "") == "test" else "models"
            code, base_url, api_key, model = await _resolve_target(db, body)
            target_id = (code or base_url)[:128]
            models: list[str] = []
            result = None
            try:
                if mode == "test":
                    # 「测试连接」问的是「这个地址+密钥+模型能不能对话」，
                    # 所以**先**探对话端点。顺序反过来会误判：不少 OpenAI
                    # 兼容网关没有开放 ``GET /models``（403/404），但
                    # ``POST /chat/completions`` 一切正常。
                    try:
                        result = await probe_chat(base_url, api_key, model)
                    except LlmProbeError as exc:
                        # 402/429 是「额度/限流」，不是「配置写错」。要分清
                        # 这两者，得知道地址与密钥**本身**是好的——用模型
                        # 列表再验一次：拿到了就说明连接没问题，只是对话这
                        # 一环被额度挡住了。
                        if exc.status_code in {402, 429}:
                            try:
                                models = await fetch_models(base_url, api_key)
                            except LlmProbeError:
                                models = []
                        raise
                    try:
                        models = await fetch_models(base_url, api_key)
                    except LlmProbeError:
                        models = []
                else:
                    models = await fetch_models(base_url, api_key)
            except LlmProbeError as exc:
                await audit_principal_action(
                    db,
                    principal,
                    action="llm.probe",
                    target_type="llm_endpoint",
                    target_id=target_id,
                    tenant_id=principal.tenant_id,
                    outcome="denied",
                    detail={"mode": mode, "ok": False, "reason": exc.code},
                )
                await db.commit()
                payload: dict[str, Any] = {
                    "ok": False,
                    "errorCode": exc.code,
                    "message": str(exc),
                    "models": models,
                }
                if mode == "test" and exc.status_code in {402, 429}:
                    payload["limited"] = True
                return json_response_no_store(payload, status_code=400)
            await audit_principal_action(
                db,
                principal,
                action="llm.probe",
                target_type="llm_endpoint",
                target_id=target_id,
                tenant_id=principal.tenant_id,
                detail={
                    "mode": mode,
                    "ok": True,
                    "model": result.model if result else "",
                    "latency_ms": result.latency_ms if result else 0,
                },
            )
            await db.commit()
            payload = {"ok": True, "mode": mode, "models": models}
            if result is not None:
                payload.update(
                    model=result.model,
                    latencyMs=result.latency_ms,
                    reply=result.reply,
                )
            return json_response(payload)
        finally:
            await db.close()
