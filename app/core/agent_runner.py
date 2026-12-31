"""单 Agent 执行：OpenAI 兼容协议流式调用（设计文档 §6.3）。

要点：
- 统一走 ``/v1/chat/completions``，``base_url`` 可覆盖，OpenAI / DeepSeek / Qwen /
  vLLM 全部可接；
- 接口地址与 Key 来自数据库，按 priority 尝试；尚未输出内容时失败会自动切换；
- 每个 delta 转成 ``token`` / ``reasoning`` / ``tool_call`` 事件交给 RunHub；
- **全程只用异步调用**：AsyncOpenAI + asyncio，禁止任何同步阻塞；
- 每个 chunk 都检查取消标志，用户点「停止」后当前流立即收尾。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from openai import APIError, AsyncOpenAI, NOT_GIVEN

from app.config.settings import settings
from app.core.agent_runtime import agent_max_tool_rounds, effective_tool_names
from app.core.crypto import decrypt
from app.core.errors import RunCancelled, SensitiveContentError, ToolLoopExceeded
from app.core.llm_endpoints import LlmEndpointSpec, legacy_agent_endpoint
from app.core.mcp.naming import is_mcp_name, parse_qualified_name
from app.core.run_hub import RunEventDTO, RunHub
from app.core.sensitive import screen_text
from app.core.studio_context import (
    StudioExecContext,
    reset_exec_context,
    set_exec_context,
)
from app.core.tool_audit import (
    failure_type_for_exception,
    record_tool_audit,
)
from app.core.tool_gates import gate_for as tool_gate_for
from app.core.tool_policy import ToolPolicy, policy_for
from app.core.tools import build_openai_tools, execute_tool
from app.core.trace import child_traceparent
from app.models.agent import Agent
from app.models.enums import EventType

logger = logging.getLogger(__name__)

#: 工具超时后等「取消落地」的上限（秒）。取消要沿 ``execute_tool`` 传到远端请求
#: （MCP 的 handler task / studio 的 gRPC 调用），有界等待避免节点卡在「取消迟迟
#: 不落地」上；超时就不再等，但闸门名额仍按已发生的等待释放。
TOOL_CANCEL_GRACE_SEC = 2.0


def _truncate(text: str) -> str:
    """截断过长的工具结果。

    工具结果要回灌进下一轮的 prompt，不截断的话一个返回 1MB 的工具能把 prompt
    撑爆，而 token 账单按字符走。

    Args:
        text: 工具返回的原始文本。

    Returns:
        截断后的文本（超长时带一个说明标记）。
    """
    limit = settings.tool_result_max_chars
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（结果过长，已截断到 {limit} 字符）"


def _tool_source(tool_calls: list[dict]) -> str:
    """一批工具调用的来源：``builtin`` 还是 ``mcp``。

    Args:
        tool_calls: OpenAI 的 tool_calls 列表。

    Returns:
        只要有一个是 MCP 限定名就返回 ``"mcp"``，否则返回 ``"builtin"``。
    """
    for tc in tool_calls or ():
        fn = (tc or {}).get("function") or {}
        if is_mcp_name(fn.get("name") or ""):
            return "mcp"
    return "builtin"


def _mcp_server_of(tool_name: str) -> str | None:
    """工具名属于哪台 MCP 服务器。

    Args:
        tool_name: 模型请求的工具名。

    Returns:
        服务器 code；不是 MCP 工具或名字形状不对时返回 ``None``。
    """
    if not is_mcp_name(tool_name):
        return None
    try:
        server_code, _ = parse_qualified_name(tool_name)
    except ValueError:
        return None
    return server_code


@dataclass(slots=True)
class AgentResult:
    text: str = ""
    reasoning: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    # 用了几轮工具调用（V3.2）。0 表示模型没要过工具。
    tool_rounds: int = 0
    # V4.17：JSON 输出由编排器解析/校验后回填，供下游模板按字段寻址。
    # ``json_value`` 可以是 ``None``（合法 JSON null），所以必须同时看
    # ``response_format`` 才能判断是否存在结构化产出。
    response_format: str = "text"
    json_value: Any = None


class LLMClientFactory:
    """按 (base_url, api_key) 复用 AsyncOpenAI 客户端，避免重复建 httpx 连接池。"""

    def __init__(self, max_clients: int = 32) -> None:
        """维护 ``(base_url, api_key) → AsyncOpenAI`` 的客户端缓存表。

        缓存键里放的是**解密后的明文 key**：``api_key_cipher`` 每次加密密文都
        不同（Fernet 随机 IV），若拿密文做键，同一个 Agent 每换一次配置就会新建
        一个客户端，httpx 连接池永远复用不上。

        ``max_clients`` 给缓存封顶：管理端反复改 Agent 的 base_url / api_key
        会不断产生新键，而每个 ``AsyncOpenAI`` 都带着一个 httpx 连接池——不封顶
        的话这些连接池会跟着进程活到死，一个都不释放。
        """
        self._clients: dict[tuple[str, str], AsyncOpenAI] = {}
        self._max_clients = max_clients
        # base_url → 该端点是否支持 stream_options.include_usage。
        # 降级过一次就记住，别让每个工具轮次都重付一次必然被拒的请求。
        self._supports_usage: dict[str, bool] = {}

    def get(self, endpoint: LlmEndpointSpec) -> AsyncOpenAI:
        """按 ``(base_url, api_key)`` 取复用客户端，缺失时现建一个。

        Args:
            endpoint: 数据库接口配置快照。``api_key_cipher`` 存的是密文，这里会
                先解密；明文为空时用 ``"EMPTY"`` 占位，让本地 vLLM / Ollama 这类
                不校验 key 的端点也能正常调用。

        Returns:
            可直接 ``await client.chat.completions.create(...)`` 的异步客户端。

        注意构造时 ``max_retries=0``：重试节奏由编排器的节点级指数退避统一负责，
        否则 SDK 会在内部悄悄重试，把 SSE 吐字一起卡住。
        """
        base_url = endpoint.base_url.rstrip("/")
        api_key = decrypt(endpoint.api_key_cipher) or "EMPTY"
        key = (base_url, api_key)
        client = self._clients.get(key)
        if client is None:
            client = AsyncOpenAI(
                base_url=base_url,
                api_key=api_key,
                timeout=settings.openai_timeout,
                max_retries=0,  # 重试策略由节点的指数退避统一负责
            )
            self._clients[key] = client
            self._evict_if_needed()
        return client

    def _evict_if_needed(self) -> None:
        """缓存超限时淘汰最旧的一个客户端（并关掉它的连接池）。"""
        while len(self._clients) > self._max_clients:
            oldest_key = next(iter(self._clients))
            victim = self._clients.pop(oldest_key)
            try:
                # 关闭是协程，但这里不能 await（get() 是同步方法）。
                # 交给事件循环的尾巴去关：直接丢弃的话，httpx 的连接池会等到
                # GC 才释放——而连接池的 __del__ 不可靠。
                asyncio.get_running_loop().create_task(victim.close())
            except RuntimeError:  # pragma: no cover - 没有运行中的事件循环
                pass

    def supports_usage(self, endpoint: LlmEndpointSpec) -> bool:
        """该端点是否支持 ``stream_options.include_usage``。

        第一次按 True 试；端点报错后降级并**记住**，之后的请求都不再带这个
        参数。降级不粘性的话，工具闭环的每一轮都会重付一次必然被拒的请求
        （实测 3 次调用 = 6 个 HTTP 请求，其中 3 个是 400），而整条 run 的
        token 用量还会被记成 0。
        """
        return self._supports_usage.get(endpoint.base_url.rstrip("/"), True)

    def mark_no_usage(self, endpoint: LlmEndpointSpec) -> None:
        """记住「这个端点不支持 include_usage」，后续请求不再带它。"""
        self._supports_usage[endpoint.base_url.rstrip("/")] = False

    async def aclose(self) -> None:
        """关闭并清空所有缓存客户端（进程退出时调用）。

        关连接是为了让底层 httpx 连接池释放文件描述符；清空缓存是为了让下次调用
        按新配置（例如换过 base_url）重新建连接，而不是拿到一个已失效的旧实例。
        """
        for client in self._clients.values():
            await client.close()
        self._clients.clear()


_client_factory = LLMClientFactory()


class AgentRunner:
    """执行单个节点。每产生一个 delta 就 emit 一次事件。"""

    def __init__(
        self,
        agent: Agent,
        node_id: str,
        run_id: int,
        hub: RunHub,
        is_cancelled: Callable[[], bool] | None = None,
        user_texts: list[str] | None = None,
        endpoints: Sequence[LlmEndpointSpec] | None = None,
        emit_events: bool = True,
    ) -> None:
        """绑定一次「节点 × run」的执行上下文。

        关键状态：
        - ``hub``：事件出口，token / reasoning / tool_call 都经它分配 seq；
        - ``is_cancelled``：取消探针，默认恒为 False，便于单测脱离 RunHub 直接
          构造 Runner。编排器会传入 ``hub.is_cancelled`` 的闭包，每个 chunk 轮询
          一次，用户点「停止」后当前流在下一个 chunk 收尾；
        - ``user_texts``：**用户撰写的**、需要过敏感词筛的文本。编排器会显式
          指明「哪些是用户写的」——见 :meth:`_guard_sensitive` 的说明。不给就
          退回「筛所有 user 角色的消息」，保护直接复用本模块的调用方。
        - ``endpoints``：数据库接口配置快照，已按优先级排序。直接构造 Runner
          的测试与旧调用方不传时，使用 Agent 内嵌地址作为单元素兼容链。
        """
        self.agent = agent
        self.node_id = node_id
        self.run_id = run_id
        self.hub = hub
        self.is_cancelled = is_cancelled or (lambda: False)
        self.user_texts = user_texts
        # 内部辅助调用（如会话摘要压缩）只借流式协议拿文本，不向用户的
        # 事件流里塞 system 角色看不见的 token / tool 事件。
        self.emit_events = emit_events
        # 显式空元组表示「存在配置但当前没有可用连接」，不能退回旧内嵌地址；
        # 只有调用方完全没提供 endpoints（None）时才走升级前兼容路径。
        self.endpoints = (
            tuple(endpoints)
            if endpoints is not None
            else (legacy_agent_endpoint(agent),)
        )
        # 当前已确认可用的端点。一次流式调用内若发生故障切换，后续工具轮次
        # 从成功端点继续，避免每一轮都先重试一个已知失败的配置。
        self._endpoint_index = 0
        # 只在本次端点尝试中记录是否已经把内容发给客户端。已经吐字后重试另一
        # 端点会产生重复文本，因此只能失败，不能做无缝切换。
        self._attempt_emitted_output = False
        # 工具并发闸门**不在这里**建：Runner 是「一次节点执行」的生命周期
        # （编排器每个节点新建一个），建在实例上等于「每节点 × 每工具名」各一个
        # 信号量，并行分支数会把上限乘掉。闸门在
        # :mod:`app.core.tool_gates` 的进程级注册表里，按工具名索引。

    async def run(
        self, messages: list[dict], *, force_no_tools: bool = False
    ) -> AgentResult:
        """流式跑完一次对话，把每个 delta 实时发出去。

        流式调用有两个协议坑：
        1. 部分自建 / vLLM 端点不支持 ``stream_options.include_usage``。这里先
           带上请求，报错后退回无 usage 的形式重试一次，而不是直接判失败；
        2. ``tool_calls`` 是**分片**下发的——id 和 function.name 通常只出现在首片，
           arguments 是逐片拼接的 JSON 字符串，必须按 index 攒到流结束才完整。

        每个 chunk 开头查一次取消标志，所以「停止」的响应延迟约等于一个 chunk
        的间隔；``finally`` 里保证关流，异常路径不会泄漏 httpx 连接。

        Args:
            messages: 已装配好的 system + 历史上下文 + 本轮输入。
            force_no_tools: 为 True 时在协议层禁止再要工具
                （``tool_choice="none"``）。工具轮次预算的**最后一轮**用它把模型
                按回「直接作答」（V4.13，见 :meth:`run_with_tools`）。

        Returns:
            ``AgentResult``：完整文本、思维链、工具调用与 usage 汇总。

        Raises:
            RunCancelled: 用户取消，或编排器在重试间隙置了取消标志。
            APIError: 端点返回错误且重试次数耗尽（由编排器决定是否重试）。
            SensitiveContentError: 消息里命中敏感内容（LLM 边界兜底）。
        """
        # LLM 边界的最后一道过滤。API 层已经拦过一遍，这里再拦一次，是为了让
        # 「进入 LLM 的内容一定被过滤过」这条不变量对**所有路径**成立——历史
        # 消息、绕开 API 的内部调用、别的服务复用本模块，都逃不掉这一关。
        await self._guard_sensitive(messages)

        if not self.endpoints:
            raise RuntimeError("没有可用的 LLM 接口配置")

        last_exc: APIError | None = None
        for index in range(self._endpoint_index, len(self.endpoints)):
            endpoint = self.endpoints[index]
            self._attempt_emitted_output = False
            try:
                result = await self._run_endpoint(
                    messages, endpoint, force_no_tools=force_no_tools
                )
            except APIError as exc:
                if self.is_cancelled():
                    raise RunCancelled(f"run {self.run_id} 已被取消") from exc
                if self._attempt_emitted_output:
                    # 已经向客户端吐出 token/reasoning 后不能重放另一端点：那会
                    # 产生重复文本，且无法判断用户已经看到多少。
                    raise
                last_exc = exc
                if index + 1 < len(self.endpoints):
                    logger.warning(
                        "LLM 接口 %s（%s）失败，切换到下一配置",
                        endpoint.display_name,
                        endpoint.code,
                    )
                continue
            self._endpoint_index = index
            return result

        assert last_exc is not None
        raise last_exc

    async def _run_endpoint(
        self,
        messages: list[dict],
        endpoint: LlmEndpointSpec,
        *,
        force_no_tools: bool = False,
    ) -> AgentResult:
        """在单一接口上完成一次流式调用。

        调用方负责在失败且尚未输出内容时切换接口；这里只保留“同一端点不支持
        ``stream_options.include_usage`` 时去掉参数再试一次”的协议兼容逻辑。

        Args:
            messages: 已装配并过滤过的消息。
            endpoint: 当前尝试的接口配置。
            force_no_tools: 透传给 :meth:`_build_kwargs`：把 ``tool_choice``
                固定成 ``"none"``。

        Returns:
            该接口返回的完整结果。
        """
        client = _client_factory.get(endpoint)
        result = AgentResult()
        stream = None
        pending_tool_calls: dict[int, dict] = {}
        want_usage = _client_factory.supports_usage(endpoint)

        try:
            while True:
                kwargs = await self._build_kwargs(
                    messages, want_usage, force_no_tools=force_no_tools
                )
                try:
                    stream = await client.chat.completions.create(**kwargs)
                    break
                except APIError as exc:
                    # 部分自建/vLLM 端点不支持 stream_options.include_usage，
                    # 去掉后重试一次即可，不影响主流程。
                    if want_usage and "stream_options" in str(exc):
                        logger.warning(
                            "端点 %s 不支持 stream_options.include_usage，退回无 usage 流",
                            endpoint.base_url,
                        )
                        # **记住这件事**：降级不粘性的话，工具闭环的每一轮都会
                        # 重付一次必然被拒的请求（实测 3 次调用 = 6 个 HTTP 请求）。
                        _client_factory.mark_no_usage(endpoint)
                        want_usage = False
                        continue
                    raise

            async for chunk in stream:
                if self.is_cancelled():
                    raise RunCancelled(f"run {self.run_id} 已被取消")

                if getattr(chunk, "usage", None):
                    u = chunk.usage
                    result.usage = {
                        "prompt_tokens": getattr(u, "prompt_tokens", 0) or 0,
                        "completion_tokens": getattr(u, "completion_tokens", 0) or 0,
                        "total_tokens": getattr(u, "total_tokens", 0) or 0,
                    }
                if not getattr(chunk, "choices", None):
                    continue

                delta = chunk.choices[0].delta

                content = getattr(delta, "content", None)
                if content:
                    result.text += content
                    self._attempt_emitted_output = True
                    await self._emit(EventType.TOKEN, content)

                # DeepSeek / Qwen 等的思维链字段
                reasoning = getattr(delta, "reasoning_content", None)
                if reasoning:
                    result.reasoning += reasoning
                    self._attempt_emitted_output = True
                    await self._emit(EventType.REASONING, reasoning)

                for tc in getattr(delta, "tool_calls", None) or ():
                    self._accumulate_tool_call(pending_tool_calls, tc)

            if pending_tool_calls:
                result.tool_calls = [pending_tool_calls[i] for i in sorted(pending_tool_calls)]
                await self._emit(
                    EventType.TOOL_CALL,
                    {
                        "node": self.node_id,
                        "toolCalls": result.tool_calls,
                        # 源信息让前端能区分「内置工具」与「外部服务器工具」
                        # （§21.12）。一批调用里只要有一个是 MCP 的，整批就算 MCP。
                        "source": _tool_source(result.tool_calls),
                    },
                )
            return result

        finally:
            if stream is not None:
                try:
                    await stream.close()
                except Exception:  # pragma: no cover
                    logger.debug("关闭 LLM 流失败", exc_info=True)

    # ------------------------------------------------------------- 工具闭环

    async def run_with_tools(self, messages: list[dict]) -> AgentResult:
        """跑一次节点，必要时让模型多轮调用工具（V3.2）。

        闭环的形状是：**模型要工具 → 执行工具 → 结果以 ``role=tool`` 回灌 →
        模型继续**，直到某一轮不再要工具。

        ## 为什么结果要回灌，而不是直接结束

        模型要工具时，它的意图是「拿到数据再回答」。直接结束等于让它话说一半就
        没了——把工具结果回灌回去，模型才有条件给出真正的答案。

        ## 文本是各轮拼接，不是只取最后一轮

        流里 emit 的 token 就是各轮的拼接，落库的 assistant 消息也是同一个拼接，
        于是「流文本 == 库文本」这条性质依然成立（设计文档 §14.3 依赖它）。
        代价是中间轮模型的过程性发言（"我先算一下"）也会进最终产出——那本来就是
        它说出口的话，留在上下文里不算错。

        ## 工具报错不直接失败节点

        工具执行失败时把错误文本回灌给模型，让它有机会自己纠正（换个参数、或者
        干脆不用这个工具）。真正兜不住的是「模型一直调同一个必失败的工具」，
        那由轮次上限收口。

        ## 轮次预算怎么算

        ``tool_max_rounds`` 是**模型调用次数**的上限，不是工具执行次数。预算的
        实际效果是：模型最多能用上 ``max_rounds - 1`` 个工具结果，并在第
        ``max_rounds`` 次调用里给出最终答案。

        最后一轮不只是「希望它不要工具」，而是**协议层直接把工具收走**
        （``tool_choice="none"``，V4.13）：既然这一轮再要工具也没有下一轮去读
        结果，那就别让它去要——旧行为是模型顺手要了一次工具就被判「陷住」、
        整个节点失败，而它本可以拿着已有的工具结果把话说完。端点不认
        ``tool_choice``、仍然返回工具调用时，才按「陷住」收口：那次工具
        **不执行**，直接失败。

        Args:
            messages: 已装配好的 system + 历史上下文 + 本轮输入。

        Returns:
            ``AgentResult``：各轮拼接的文本、全部工具调用、累计 usage。

        Raises:
            ToolLoopExceeded: 工具调用轮数超过上限。
            RunCancelled: 用户取消。
            APIError: 端点返回错误且重试次数耗尽（由编排器决定是否重试）。
        """
        convo = list(messages)
        total_text = ""
        total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        all_tool_calls: list[dict] = []
        rounds = 0
        max_rounds = agent_max_tool_rounds(self.agent)

        for round_no in range(1, max_rounds + 1):
            # 最后一轮：协议层收走工具（``tool_choice="none"``），让模型直接给最终答案。
            is_last_round = round_no == max_rounds
            result = await self.run(convo, force_no_tools=is_last_round)
            total_text += result.text
            for key in total_usage:
                total_usage[key] += result.usage.get(key, 0)

            if not result.tool_calls:
                result.text = total_text
                result.usage = total_usage
                result.tool_calls = all_tool_calls
                result.tool_rounds = rounds
                return result

            rounds = round_no
            if is_last_round:
                # 已经明令禁止工具，模型还要工具（端点不认 tool_choice）：
                # 判定它陷住了。这次工具**不执行**——没有下一轮去消费结果，
                # 白跑一次。直接失败，把「陷住了」告诉用户。
                break

            all_tool_calls.extend(result.tool_calls)
            # 模型这一轮说的话要原样带回去——OpenAI 协议要求 assistant 消息带上
            # 与后续 tool 消息配对的 tool_calls（id 必须一致）
            convo.append({
                "role": "assistant",
                "content": result.text or None,
                "tool_calls": result.tool_calls,
            })

            outcomes = await asyncio.gather(
                *(self._execute_one_tool_call(tc) for tc in result.tool_calls),
                return_exceptions=True,
            )
            first_error: BaseException | None = None
            for outcome in outcomes:
                if isinstance(outcome, BaseException):
                    first_error = first_error or outcome
                    continue
                tc, name, ok, output = outcome
                convo.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id") or "",
                    "name": name,
                    "content": output,
                })
            if first_error is not None:
                raise first_error

        raise ToolLoopExceeded(max_rounds)

    async def _maybe_emit_mcp_unavailable(self, server: str, tool: str) -> None:
        """MCP 工具调不通、且服务器已被判为不可用时，发一条 ``mcp_unavailable``。

        这条事件是**非终止**的（§21.12）：它只告诉前端「这个 Agent 的一部分
        能力现在不可用」，run 该继续还是继续——工具失败按 §17.5 的口径回灌给
        模型，让模型自己决定换一条路。

        只在「连接管理器确实把这台服务器标成不可用」时才发：工具本身报错
        （参数不对、工具抛异常）不代表服务器掉线。
        """
        from app.core.mcp.manager import mcp_manager

        if mcp_manager.is_available(server):
            return
        await self._emit(
            EventType.MCP_UNAVAILABLE,
            {
                "server": server,
                "reason": mcp_manager.unavailable_reason(server) or "连接不可用",
                "tool": tool,
            },
        )

    # ------------------------------------------------------------- 内部

    async def _guard_sensitive(self, messages: list[dict]) -> None:
        """发送前的敏感词兜底检查。

        API 层（``POST /api/conversations/{id}/messages``）已经拦过一遍了，
        这里再拦一次不是重复劳动，而是补上那条**兜底缝**：历史消息是早于过滤
        功能入库的，绕开 API 的内部调用、以及复用本模块的别的服务，都不会
        走 API 层那道检查。有了这一关，「进入 LLM 的内容一定被过滤过」才是
        一条对所有路径成立的**不变量**，而不是一句约定。

        ## 只筛「用户撰写的」文本

        编排器会显式传 ``user_texts``：会话历史里用户写的那些消息，加上本轮的
        原始用户输入。**不筛渲染后的 inputTemplate**——那个模板里混进了上一个
        节点的模型产出（``{{upstream}}``），而模型产出**已经进过模型了**，
        再筛它没有安全收益，只有一个坏处：上游节点只要在回答里提到某个敏感
        词，下游节点就会因为「内容违规」而失败，而这条错误会**算在用户头上**
        （提示词明明没问题，提示的却是「请调整措辞」）。

        不传 ``user_texts`` 时退回「筛所有 user 角色的消息」——那是给直接复用
        本模块的调用方兜底的路径，它们的消息里没有上游产物的混入。

        ## 不阻塞事件循环

        判定是纯 CPU 计算（numpy 稀疏点积），但一条 4000 字的消息要 20 ms
        左右、整段上下文更多。同步跑在事件循环里就是**整个 worker 停摆**——
        同进程所有 SSE 流、心跳、API 请求一起卡住。所以放到线程里执行。
        """
        if self.user_texts is not None:
            candidates = list(self.user_texts)
        else:
            candidates = [
                m.get("content")
                for m in messages
                if isinstance(m, dict) and m.get("role") == "user"
            ]

        for text in candidates:
            if not isinstance(text, str) or not text.strip():
                continue
            # 放线程里跑：判定是纯 CPU，但耗时足够长，长到会让事件循环卡住
            verdict = await asyncio.to_thread(screen_text, text)
            if verdict is None or not verdict.hit:
                continue
            # 只记分数和位置，不记命中词——把敏感词写进日志等于给日志库造一份副本。
            logger.warning(
                "LLM 边界拦下敏感内容：分数 %.3f，位置 %d",
                verdict.score,
                verdict.position,
            )
            raise SensitiveContentError(
                "内容包含不被允许的请求，请调整措辞后重试",
                data={"score": verdict.score, "excerpt": verdict.excerpt},
            )

    def _allowed_tools(self) -> list[str]:
        """该 Agent 被授权的工具名白名单（空列表 = 一个都不允许）。

        没配 tools 的 Agent 模型看不到任何工具 schema；但提示词注入仍可能让它
        报出一个已知工具名。这里返回空列表（而不是 ``None`` 的「不限制」），
        把「模型看到什么」与「服务端允许执行什么」对齐。
        """
        return effective_tool_names(self.agent) or []

    async def _execute_one_tool_call(
        self, tc: dict
    ) -> tuple[dict, str, bool, str]:
        """执行一个 tool_call，并独立写审计与事件。

        多个调用由 :func:`asyncio.gather` 并行调度；同名工具再经过**进程级**
        并发闸门限制（:mod:`app.core.tool_gates`：按工具名索引，跨节点、跨并行
        分支共享同一个上限）。返回值保持与原调用列表一一对应，调用方据此按
        协议顺序回灌。
        """
        fn = tc.get("function") or {}
        name = fn.get("name") or ""
        tool_call_id = str(tc.get("id") or "")
        arguments = fn.get("arguments") or "{}"
        policy = policy_for(self.agent.tool_policy, name)
        started = time.monotonic()
        exec_token = set_exec_context(
            StudioExecContext(
                run_id=str(self.run_id),
                node_id=str(self.node_id),
                tool_call_id=tool_call_id,
                traceparent=child_traceparent(),
            )
        )
        try:
            gate = tool_gate_for(name)
            async with gate.slot(policy.max_concurrency):
                try:
                    ok, output = await self._run_tool_with_timeout(
                        name, arguments, policy
                    )
                except asyncio.TimeoutError:
                    duration_ms = int((time.monotonic() - started) * 1000)
                    # 文案**不说「已中止」**：超时后我们只是放弃本地等待，并把
                    # 取消尽量传回远端（MCP 请求会被取消、studio 侧容器会被终止）
                    # ——但远端是否真的停下并没有保证。审计与提示词都不能承诺
                    # 一个我们兑现不了的事实（I7）。
                    message = (
                        f"错误：工具「{name}」执行超过 "
                        f"{policy.timeout_sec:g} 秒，已放弃等待，"
                        "远端可能仍在执行。"
                    )
                    await record_tool_audit(
                        run_id=self.run_id,
                        node_id=self.node_id,
                        tool_call_id=tool_call_id,
                        tool_name=name,
                        arguments=arguments,
                        ok=False,
                        output=message,
                        duration_ms=duration_ms,
                        failure_type="timeout",
                    )
                    return tc, name, False, message
                except Exception as exc:
                    duration_ms = int((time.monotonic() - started) * 1000)
                    await record_tool_audit(
                        run_id=self.run_id,
                        node_id=self.node_id,
                        tool_call_id=tool_call_id,
                        tool_name=name,
                        arguments=arguments,
                        ok=False,
                        output=(
                            None
                            if isinstance(exc, SensitiveContentError)
                            else str(exc)
                        ),
                        duration_ms=duration_ms,
                        failure_type=failure_type_for_exception(exc),
                    )
                    raise
        finally:
            reset_exec_context(exec_token)

        duration_ms = int((time.monotonic() - started) * 1000)
        await record_tool_audit(
            run_id=self.run_id,
            node_id=self.node_id,
            tool_call_id=tool_call_id,
            tool_name=name,
            arguments=arguments,
            ok=ok,
            output=output,
            duration_ms=duration_ms,
        )
        output = _truncate(output)
        server = _mcp_server_of(name)
        await self._emit(
            EventType.TOOL_RESULT,
            {
                "tool": name,
                "ok": ok,
                "summary": output[:200],
                "source": "mcp" if server else "builtin",
                "server": server,
                "durationMs": duration_ms,
            },
        )
        if server and not ok:
            await self._maybe_emit_mcp_unavailable(server, name)
        return tc, name, ok, output

    async def _run_tool_with_timeout(
        self,
        name: str,
        arguments: str,
        policy: ToolPolicy,
    ) -> tuple[bool, str]:
        """跑一次工具；超过策略时限就**取消**它并放弃等待（I7）。

        超时不能只是「不等了」：``asyncio.wait`` 超时后这里会 ``cancel`` 掉执行
        任务，取消会沿着 ``execute_tool`` 传下去——MCP 侧把取消落到远端请求上
        （``McpConnection`` 不再让 ``_handle`` 在后台继续跑）、studio 侧取消
        gRPC 调用后服务端会终止一次性容器。取消是尽力而为，所以调用方对模型的
        文案是「已放弃等待，远端可能仍在执行」。

        取消之后**有界等待**它真正收尾再返回：外层还占着并发闸门的名额，不等
        取消落地就释放等于在超时路径上把并发上限放飞（远端还在跑，名额已经
        还回去了）。

        Args:
            name: 工具名。
            arguments: 模型给的参数（JSON 字符串）。
            policy: 该工具的策略（取 ``timeout_sec``）。

        Returns:
            ``(ok, text)``，与 :func:`execute_tool` 一致。

        Raises:
            asyncio.TimeoutError: 超过 ``policy.timeout_sec``。
            SensitiveContentError: 工具结果命中敏感词（由统一出口抛出）。
        """
        task = asyncio.create_task(
            execute_tool(
                name,
                arguments,
                allowed=self._allowed_tools(),
            )
        )
        done, _pending = await asyncio.wait({task}, timeout=policy.timeout_sec)
        if task not in done:
            task.cancel()
            await asyncio.wait({task}, timeout=TOOL_CANCEL_GRACE_SEC)
            if task.done() and not task.cancelled():
                # 取走异常，避免 "Task exception was never retrieved" 噪音。
                task.exception()
            raise asyncio.TimeoutError
        return task.result()

    @staticmethod
    def _split_turns(messages: list[dict]) -> list[list[dict]]:
        """把消息列表切成「轮次」。

        一轮 = 一条 assistant（带 tool_calls）+ 它后面紧跟的那些 tool 消息，
        或者一条单独的消息。

        为什么要切：OpenAI 协议要求 ``role="tool"`` 的消息必须紧跟在发起它的
        那条 assistant(tool_calls) 后面。裁剪时如果从中间切开，模型端会直接
        报错——「messages with role 'tool' must be a response to a preceding
        message with 'tool_calls'」。所以裁剪只能按轮次为单位。
        """
        turns: list[list[dict]] = []
        i = 0
        while i < len(messages):
            m = messages[i]
            if isinstance(m, dict) and m.get("role") == "assistant" and m.get("tool_calls"):
                j = i + 1
                while j < len(messages) and messages[j].get("role") == "tool":
                    j += 1
                turns.append(messages[i:j])
                i = j
            else:
                turns.append([m])
                i += 1
        return turns

    def _trim_to_budget(self, messages: list[dict]) -> list[dict]:
        """按 token 预算裁剪消息：保住 system + 最近的几轮。

        ## 为什么 LLM 边界要再裁一次

        会话历史已经按 ``context_max_tokens`` 装配过了，但那只是**第一道**：
        工具闭环每轮回灌 assistant + tool，prompt 逐轮变长；多节点 workflow 的
        ``state["context"]`` 更是线性累加。两条路都会让最终 prompt 远超预算，
        于是 ``context_max_tokens`` 这个配置形同虚设，最后撞上游的 context
        window，节点以一条不可读的 provider 400 失败。

        裁剪以**轮次**为单位（见 :meth:`_split_turns`），保住 system 消息与
        最近的几轮；实在超预算时至少留下最近的一轮，不能把上下文清空。

        ## 开头的 system 指令一条都不裁（V4.13）

        ``messages`` 开头那段 system 消息不是「历史」，而是指令：Agent 自己的
        ``system_prompt``、技能正文、运行时上下文（时间与工具准则）、JSON 输出
        契约。旧代码只保 ``turns[0]``（system_prompt 那一条），于是上下文一紧，
        技能与「必须输出 JSON」就会被当成普通历史从头裁掉——模型掉头就忘了
        硬约束。指令比历史重要：预算再紧也是先裁历史，不是先裁指令。

        ## 「当前输入」永远保留（V4.32）

        最后一条 user 消息（渲染后的节点输入）是这次要干的活，**无论预算多紧都
        不裁**。旧算法只按「离现在最近」从后往前凑：节点先调一次工具之后，工具
        往返（assistant tool_calls + tool）追加在 user 输入**之后**，于是第二轮
        裁剪留下的会是工具往返，把 user 输入挤掉——模型只剩指令与工具结果。
        短篇小说排版节点踩到过：定稿正文在输入里，第二轮（skill_read 之后）输入
        被挤掉，模型回复「输入里没有 ``## final_story``」。所以：当前输入必留、
        最近一轮必留（工具刚返回的结果是下一步的唯一依据），其余历史再从新到旧
        补到预算为止。
        """
        budget = settings.context_max_tokens
        if budget <= 0:
            return messages
        if len(messages) <= 2:
            return messages

        from app.repo.message_repo import estimate_tokens

        def _cost(turn: list[dict]) -> int:
            """一轮消息的粗略 token 数。"""
            total = 0
            for m in turn:
                content = m.get("content")
                if isinstance(content, str):
                    total += estimate_tokens(content)
            return total

        turns = self._split_turns(messages)
        total = sum(_cost(t) for t in turns)
        if total <= budget:
            return messages

        # 开头连续的 system 轮全部保留（指令不裁）。
        head_count = 0
        while head_count < len(turns) and all(
            isinstance(m, dict) and m.get("role") == "system"
            for m in turns[head_count]
        ):
            head_count += 1
        used = sum(_cost(t) for t in turns[:head_count])

        # 「当前输入」= 最后一条 user 消息所在的轮（渲染后的节点输入）：无论
        # 预算多紧都必须保留——工具往返是追加在它**之后**的，只按「离现在最近」
        # 去留会在第二轮把输入挤掉（见 docstring 的 V4.32）。
        input_index = next(
            (
                index
                for index in range(len(turns) - 1, head_count - 1, -1)
                if any(
                    isinstance(m, dict) and m.get("role") == "user"
                    for m in turns[index]
                )
            ),
            None,
        )
        chosen: set[int] = set()
        if input_index is not None:
            chosen.add(input_index)
            used += _cost(turns[input_index])

        # 其余按「从新到旧」补：本轮的工具往返先补，再补更早的历史，预算装不下
        # 就停。**最后一轮无条件保留**——工具刚返回的结果是模型下一步的唯一
        # 依据，丢了它模型只会原地重调同一个工具。
        last_index = len(turns) - 1
        for index in range(last_index, head_count - 1, -1):
            if index in chosen:
                continue
            cost = _cost(turns[index])
            if index != last_index and used + cost > budget:
                break
            chosen.add(index)
            used += cost

        return [
            m
            for index, turn in enumerate(turns)
            if index < head_count or index in chosen
            for m in turn
        ]

    async def _build_kwargs(
        self,
        messages: list[dict],
        want_usage: bool,
        *,
        force_no_tools: bool = False,
    ) -> dict[str, Any]:
        """拼 ``chat.completions.create`` 的参数。

        ``extra_params`` 里的自定义键（top_p、seed、thinking 等）在最后覆盖基础
        值，优先级最高——改 Agent 配置就能调参，不用改代码。``tool_choice`` 是
        唯一例外：没配 tools 时带上它会被多数端点拒掉，所以此时跳过。

        ``tools`` 存的是**工具名**（见 :mod:`app.core.tools`），这里从注册表展开成
        OpenAI 的 function-calling schema。展开而不是透传的原因见该模块的说明：
        「模型能调的」与「服务端能执行的」必须是同一张表。

        Args:
            messages: 已装配好的 system + 会话历史 + 本轮输入。
            want_usage: 为 False 时不带 ``stream_options``，用于兼容不支持
                ``include_usage`` 的端点（配合 run() 里的重试逻辑）。
            force_no_tools: 为 True 时把 ``tool_choice`` 固定成 ``"none"``（最后
                一轮强制收尾），压过 ``extra_params.tool_choice``。
        """
        extra = self.agent.extra_params or {}
        messages = self._trim_to_budget(messages)
        kwargs: dict[str, Any] = {
            "model": self.agent.model,
            "messages": messages,
            "temperature": float(self.agent.temperature or 0.7),
            "max_tokens": self.agent.max_tokens or 2048,
            "stream": True,
        }
        tools = await build_openai_tools(
            effective_tool_names(self.agent),
        )
        if tools:
            kwargs["tools"] = tools
            if force_no_tools:
                # 最后一轮：协议层禁止再要工具，逼模型直接给出最终答案。
                kwargs["tool_choice"] = "none"
            elif extra.get("tool_choice") is not None:
                kwargs["tool_choice"] = extra["tool_choice"]
        if want_usage:
            kwargs["stream_options"] = {"include_usage": True}
        # extra_params 里的自定义参数（如 top_p、seed、thinking）优先级最高
        for k, v in extra.items():
            if k == "tool_choice" and (not tools or force_no_tools):
                # 没工具时带 tool_choice 会被多数端点拒；强制收尾时不允许
                # 被 extra_params 里的 tool_choice 覆盖回去。
                continue
            kwargs[k] = v
        return kwargs

    async def _emit(self, event_type: EventType, payload: Any) -> RunEventDTO | None:
        """发一个节点事件，自动补上 ``node`` 字段。

        字符串 payload 包成 ``{"content": ...}``（token / reasoning），其余按
        dict 合并进去（tool_call）——前端只认「统一的 node + 扁平字段」这一种
        结构，不必为每种事件写分支。

        seq 的分配与顺序保证由 ``RunHub.emit`` 负责：它在同一把锁里完成
        「分配 seq → 追加落库队列 → 广播订阅者」，所以这里**不能**绕过 hub
        自己发事件，否则 seq 与广播顺序就会脱节，前端会看到乱序。
        """
        if not self.emit_events:
            return None
        body = {"node": self.node_id}
        if isinstance(payload, str):
            body["content"] = payload
        else:
            body.update(payload)
        return await self.hub.emit(self.run_id, event_type, body)

    @staticmethod
    def _accumulate_tool_call(store: dict[int, dict], tc: Any) -> None:
        """把一个 tool_call 分片合并进 ``store``。

        OpenAI 协议把一次工具调用拆成多片下发：``id`` 和 ``function.name`` 通常
        只出现在首片，``arguments`` 是逐片拼接的 JSON 字符串。所以 name 用覆盖、
        arguments 用累加，且每片都可能缺字段，必须能容忍 None。

        按 ``tc.index`` 建槽而非按到达顺序追加——并行工具调用的分片是交错到达的，
        按顺序拼会得到张冠李戴的参数。

        Args:
            store: 按 index 累积的结果字典，流结束时据此还原完整 tool_calls。
            tc: 当前 chunk 里的一个 tool_call 分片。
        """
        idx = getattr(tc, "index", 0) or 0
        slot = store.setdefault(
            idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
        )
        if getattr(tc, "id", None):
            slot["id"] = tc.id
        fn = getattr(tc, "function", None)
        if fn is not None:
            if getattr(fn, "name", None):
                slot["function"]["name"] = fn.name
            if getattr(fn, "arguments", None):
                slot["function"]["arguments"] += fn.arguments
