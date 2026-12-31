"""用 LangGraph 表达 workflow 的执行图（设计文档 §6.2，V2 起）。

V1 的编排是一个手写循环：``for node in definition.linear_order()``。它在 V1 的
「线性流水线」约束下是对的，但一旦要做条件路由、DAG、人工审批，就得重写这个循环
——而这类图编排恰恰是 LangGraph 的强项。

## 边界：LangGraph 只做控制流，不做「事件的持久化」

**事件流仍然不挂 checkpointer。** 本服务已经有自己的、经过验证的事件日志：

- Redis Stream（V2）——回放源，emit 时同步写入；
- MySQL ``run_event``——长期归档。

若再让 checkpointer 存事件，就会出现**两个真相来源**：节点状态存一份、事件序列存
一份，两者可能不一致，而且续传要同时读两个地方。LangGraph 换来的是控制流表达力，
不是持久化需求，所以事件这边只要控制流。

**但 V3.1 的人工审批需要知道「暂停在哪」**——这一条 checkpointer 恰好擅长。于是职责
被清楚地切开：

| 存什么 | 存在哪 | 回答什么问题 |
| --- | --- | --- |
| 对外事件流 | Redis Stream + MySQL ``run_event`` | 发生过什么 |
| 图状态（暂停点） | LangGraph checkpointer | 停在哪、恢复时接着怎么跑 |

两者不重叠。审批恢复时用的是 checkpointer 里的图状态，客户端看到的进度仍然是
事件流里的事件——**事件流始终是客户端的唯一真相**。

## 为什么仍然保留节点内的重试与取消检查

图引擎负责「下一个节点是谁」，而「这个节点怎么跑」仍然由编排器决定：

- **重试/退避**留在节点函数里。LangGraph 的重试语义（``RetryPolicy``）与我们要的
  「指数退避 + 写 run_step + 取消时立即中止」并不等价，自己写更可控。
- **取消检查**每个节点开头做一次。``hub.is_cancelled`` 只读进程内布尔字段，不 await，
  在这里检查的代价可以忽略；而放到图外面就没有「进入下一个节点前」的统一拦截点了。

## V3：DAG 与条件边

两条扩展线都落在本文件与 :mod:`app.core.workflow_def` 里，
:meth:`NodeRunner.execute_node` 一行都没动——这正是 V2-b 拆分时要的效果：

- **DAG**：无条件出边逐条 ``add_edge``（并行分叉），多入边自动汇聚。
- **条件边**：整组交给 ``add_conditional_edges``，路由函数在
  :func:`_make_router` 里逐条求值。
- **状态合并器**：并行分支的多个节点会在同一超步返回增量，
  :class:`RunState` 上的 reducer 是硬性要求，缺了会静默丢产出。

## V4.33：三种新节点能力都落在这里与 workflow_def 里

- **interact（用户交互）**：与审批同构——``interrupt()`` 挂起、等人回答、
  恢复后把答案写进 ``upstream``；
- **approval.rejectTarget（驳回打回）**：驳回不再一律抛 ``RunRejected``，而是
  把意见写进 ``upstream``、置一个路由信号（``decisions``），由
  :func:`_make_approval_router` 送回指定节点；
- **dispatcher（调度智能体）**：LLM 输出 ``{"next": "<节点|END>"}`` 的 JSON，
  :func:`_make_dispatch_router` 按它选下一站。

后两者形成**受控的环**：每次节点执行都记一次 ``visits``，超过
``definition.maxLoops`` 抛 :class:`LoopLimitExceeded`（而不是等 LangGraph 的
recursion_limit 抛一个没头没尾的错误）。

## V4.34：并行节点（parallel）与条件循环

- **parallel**：不调模型的控制流网关。多条无条件出边 = 并行分叉（沿用 V3 的
  ``add_edge`` 语义）；多条入边 = 并行汇聚，靠 ``add_node(..., defer=True)``
  等所有分支跑完**只执行一次**再继续。``execute_parallel`` 只发节点起止事件。
- **汇聚只跑一次**：LangGraph 默认把「每条入边的一次写入」都当成一次触发——
  两条分支长度不同时（a→b→c→join 与 a→e→join），join 会被触发两次。V4.34 给
  **入度 ≥2 的节点**加 ``defer=True``（其触发通道换成
  ``LastValueAfterFinish``：等这一波并行任务全部结束后才可用），汇聚节点因此
  只执行一次、且能看到全部分支的产出。
- **循环到条件退出**：环上有 ``when`` 条件边的「条件环」在配置期放行（见
  :func:`app.core.workflow_def._detect_cycle`）。``when`` 的求值作用域多了
  ``visits``（``visits.<节点id>`` = 该节点本次 run 已执行的次数），可以写
  「审核不通过且 ``visits.review < 3`` 才回炉」这类**带次数上限的条件退出**。
  条件永远不满足时仍由 ``maxLoops`` 兜底抛 :class:`LoopLimitExceeded`。

## V4.35：调度节点的候选名单更好选

调度节点「从下游多个节点里选一个」这条能力 V4.33 就有（出边即候选名单），
V4.35 补的是**让模型选得准**的那一半：:func:`_dispatch_instruction` 给每个候选
多带一句「这个节点负责什么」（取目标节点 prompt 的首个有效行，截断），而不是
只有一个 id 与展示名——候选一多，光看名字模型很容易派错活。
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.core.errors import RunCancelled
from app.core.expr import evaluate
from app.core.workflow_def import AgentOverrides, WorkflowDefinition, WorkflowNode
from app.models.enums import EventType

logger = logging.getLogger(__name__)


def _merge_context(left: list[dict], right: list[dict]) -> list[dict]:
    """``context`` 的 reducer：拼接两段对话。

    DAG 的并行分支会同时返回状态增量，没有 reducer 的话后写的会覆盖先写的——
    表现为「一条分支的产出凭空消失」。串行时这个 reducer 退化成 append，行为与
    V2 完全一致。
    """
    return (left or []) + (right or [])


def _merge_upstream(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """``upstream`` 的 reducer：按 key 合并。

    并行分支产出不同的 outputKey（配置期已保证 id 唯一），所以正常情况下不会撞
    key。真撞了时以 ``right`` 为准——它是最新的写入。
    """
    merged = dict(left or {})
    merged.update(right or {})
    return merged


def _merge_usage(left: dict[str, int], right: dict[str, int]) -> dict[str, int]:
    """``usage`` 的 reducer：逐 key 相加。

    并行分支各花各的 token，直接相加才是总量；串行时等价于原来在
    :meth:`NodeRunner.execute_node` 里手工累加的写法。
    """
    merged = dict(left or {})
    for k, v in (right or {}).items():
        merged[k] = merged.get(k, 0) + v
    return merged


class RunState(TypedDict):
    """图在节点之间传递的状态。

    只放**跨节点流动的数据**。每 run 固定不变的量（run_id、agents、hub……）不进
    状态：它们由闭包持有，进状态只会让类型签名变脏，还会在每次节点返回时被整体
    复制一遍。

    四个字段都带 **reducer**，这是 DAG 的硬性要求：并行分支的多个节点会在同一个
    超步里各自返回一份状态增量，没有 reducer 时 LangGraph 只能「后者覆盖前者」，
    表现为一条分支的产出凭空消失，而 run 仍以 done 正常收尾——这种丢失极难察觉。
    串行执行时 reducer 退化成原来的「整体替换」，行为不变。

    ``upstream`` 保留每个节点的原始文本（条件边与旧模板继续按字符串消费）；
    ``upstream_json`` 额外保存 JSON 节点的解析结果，供
    ``{{upstream.<outputKey>.<field>}}`` 结构化取值（V4.17）。
    """

    context: Annotated[list[dict], _merge_context]
    upstream: Annotated[dict[str, Any], _merge_upstream]
    upstream_json: Annotated[dict[str, Any], _merge_upstream]
    usage: Annotated[dict[str, int], _merge_usage]
    # V4.33：每个节点被执行的次数，环比 maxLoops 用（reducer 与 usage 同为
    # 「逐 key 相加」）。
    visits: Annotated[dict[str, int], _merge_usage]
    # V4.33：回路控制节点留下的路由信号——审批节点记 approved / rejected，
    # :func:`_make_approval_router` 据此决定走常规出边还是打回 rejectTarget。
    decisions: Annotated[dict[str, str], _merge_upstream]


class NodeOps(Protocol):
    """编排器提供给图节点的动作集合。

    刻意用 Protocol 而不是直接依赖 :class:`~app.core.orchestrator.Orchestrator`：
    本模块被编排器导入，反向依赖会成环。同时它让节点逻辑可以被单独测试。
    """

    async def set_current_node(self, run_id: int, node_id: str) -> None:
        """把 run 的当前节点写进 ``run.current_node``。"""
        ...

    async def run_with_retry(
        self,
        run_id: int,
        node: WorkflowNode,
        agent: Any,
        context: list[dict],
        rendered_input: str,
        user_input: str,
    ) -> Any:
        """跑一个节点（含重试与退避），返回带 ``.text`` / ``.usage`` 的结果。

        若节点配置了 JSON 输出，结果还会带 ``response_format="json"`` 与
        ``json_value``，供图状态保存结构化上游产出。

        ``user_input`` 是本轮的**原始**用户输入（未经模板渲染）。它与
        ``rendered_input`` 分开传，是因为敏感词过滤只该作用在用户撰写的内容
        上——``rendered_input`` 里混着上游节点的模型产出。
        """
        ...

    async def persist_message(
        self, run_id: int, conversation_id: int, agent_code: str, text: str
    ) -> None:
        """把节点产出落成 assistant 消息，供后续节点当上下文。"""
        ...

    async def finish_approval_step(
        self, run_id: int, node_id: str, approved: bool, comment: str
    ) -> None:
        """给审批节点收尾：写 run_step 的终态。"""
        ...

    async def finish_interact_step(
        self, run_id: int, node_id: str, value: str, label: str, answered_by: str
    ) -> None:
        """给交互节点收尾：写 run_step 的终态与用户的回答（V4.33）。"""
        ...


class RunRejected(Exception):
    """审批被驳回——本次 run 就此终止。

    单独一个异常类型而不是复用 ``RunCancelled``：两者在 run 表上的终态不同
    （``rejected`` vs ``cancelled``），驳回是**业务结论**，取消是**用户动作**，
    混在一起会让「这次到底发生了什么」查不清。
    """

    def __init__(self, comment: str) -> None:
        """记下驳回意见，它会成为 run 的 error_msg。"""
        super().__init__(comment or "审批被驳回")
        self.comment = comment


class LoopLimitExceeded(Exception):
    """同一节点执行次数超过 ``maxLoops``（V4.33）。

    受控的环（驳回打回、调度派活）靠它兜底：没有这条上限，评审一直驳回、
    调度一直派活就会无限循环烧 token。消息里点名是哪个节点、跑了几次、上限多少，
    编排器把它写成 run 的 error_msg。
    """

    def __init__(self, node_id: str, count: int, max_loops: int) -> None:
        """记下卡在哪个节点、这是第几次、上限是多少。"""
        super().__init__(
            f"节点 {node_id} 已执行 {count} 次，超过上限 maxLoops={max_loops}："
            f"驳回或调度把它带回过多次，已终止本次 run"
        )
        self.node_id = node_id
        self.count = count
        self.max_loops = max_loops


class NodeRunner:
    """一次 run 的逐节点执行器：每个 LangGraph 节点闭包调用它。

    把「节点要干什么」和「图怎么连」分开：前者在这里，后者由
    :func:`build_run_graph` 负责。换图结构不会碰到执行逻辑，反过来也一样。
    """

    def __init__(
        self,
        *,
        run_id: int,
        conversation_id: int,
        definition: WorkflowDefinition,
        agents: dict[str, Any],
        user_input: str,
        hub: Any,
        ops: NodeOps,
    ) -> None:
        """绑定本次 run 的执行期依赖。

        Args:
            run_id: 本次 run 的 id（事件与租约都用它）。
            conversation_id: 会话 id，落消息时需要。
            definition: 已通过配置期校验的 workflow 定义。
            agents: agentCode → Agent 行。
            user_input: 本次用户输入，用于渲染 inputTemplate。
            hub: 事件出口，同时提供取消探针。
            ops: 编排器提供的三个动作。
        """
        self.run_id = run_id
        self.conversation_id = conversation_id
        self.definition = definition
        self.agents = agents
        self.user_input = user_input
        self.hub = hub
        self.ops = ops

    async def execute_node(self, node: WorkflowNode, state: RunState) -> dict:
        """执行一个节点，返回状态增量。

        顺序与 V1 手写循环逐条对齐，**不要调换**：

        1. 先查取消——被取消的节点绝不该花钱；
        2. ``node_start`` 事件 → 写 ``run.current_node``；
        3. 渲染输入 → 带重试地跑；
        4. 累计 usage、记 ``upstream``；
        5. ``node_end`` 事件；
        6. 产出落成 assistant 消息 → 追加进上下文。

        第 6 步在第 5 步之后：``node_end`` 表示这个节点真的完了，事件先于落库，
        客户端看到节点结束就认为可以读最终消息了。
        """
        if self.hub.is_cancelled(self.run_id):
            raise RunCancelled("用户取消")

        agent = self.agents[node.agentCode]
        await self.hub.emit(
            self.run_id,
            EventType.NODE_START,
            {"node": node.id, "agentCode": node.agentCode, "model": agent.model},
        )
        await self.ops.set_current_node(self.run_id, node.id)

        rendered = self.definition.render_input(
            self.user_input,
            state["upstream"],
            state.get("upstream_json") or {},
        )
        result = await self.ops.run_with_retry(
            run_id=self.run_id,
            node=node,
            agent=agent,
            context=state["context"],
            rendered_input=rendered,
            user_input=self.user_input,
        )

        output_key = node.outputKey or node.id

        await self.hub.emit(
            self.run_id,
            EventType.NODE_END,
            {"node": node.id, "outputKey": output_key, "agentCode": node.agentCode},
        )

        await self.ops.persist_message(
            self.run_id, self.conversation_id, node.agentCode, result.text
        )

        # 返回的是**增量**而不是「基于当前 state 累加后的全量」——这是 reducer 的
        # 契约。全量 + reducer 会重复计数：串行下两个节点就把 usage 加了两轮，
        # 且数字随节点数线性膨胀；并行下更糟，两条分支各自返回全量会互相叠加。
        # 实测 2 节点各花 10/5 时，全量写法得到 30/15（应为 20/10）。
        structured: dict[str, Any] = {}
        if getattr(result, "response_format", "text") == "json":
            structured[output_key] = getattr(result, "json_value", None)
        return {
            "context": [{"role": "assistant", "content": result.text}],
            "upstream": {output_key: result.text},
            "upstream_json": structured,
            "usage": dict(result.usage),
            "visits": {node.id: 1},
        }

    async def execute_approval(self, node: WorkflowNode, state: RunState) -> dict:
        """执行一个**人工审批**节点：挂起图，等人给决策，恢复后继续。

        ## 为什么用 LangGraph 的 ``interrupt()``

        它把「图停在哪」交给 checkpointer 存，状态是**精确**的：恢复时图从暂停点
        继续，不重走前面的节点、不重跑已经花掉的 LLM 调用。对比「把状态存进
        MySQL 再从头重放」的方案，后者的条件边求值时机会与原始执行不同（边角
        情况会出错），而这里的语义是原样延续。

        ## 恢复时这个函数会被**重新执行一遍**

        LangGraph 恢复时从头重跑节点，``interrupt()`` 第二次调用是**返回**决策值
        而不是抛异常。所以：

        - ``interrupt()`` 之前的代码会跑两次 → 那里**不能有任何副作用**
          （事件、落库都不行）；
        - ``interrupt()`` 之后的代码只在恢复时跑一次 → 事件与落库都放这里。

        ``approval_required`` 事件因此由编排器在收到 ``__interrupt__`` 时发，而不是
        在这里——在这里发会被执行两遍。

        ## V4.33：驳回可以打回指定节点（``rejectTarget``）

        没有 ``rejectTarget`` 时驳回仍然抛 :class:`RunRejected` 终止 run（老行为）。
        配了 ``rejectTarget`` 时驳回**不终止**：驳回意见写进 ``upstream``（下游
        重做时从 ``{{upstream}}`` 读得到），``decisions`` 里记一笔 rejected，
        由 :func:`_make_approval_router` 把图送回目标节点。次数由
        ``maxLoops`` 兜底（见 :meth:`_check_visits`）。

        Args:
            node: 审批节点（``type=approval``）。
            state: 图状态；审批节点不读它。

        Returns:
            状态增量：审批意见进入 ``upstream``，并作为上下文里的一条备注。

        Raises:
            RunRejected: 驳回了且没配 ``rejectTarget``——本次 run 就此终止。
        """
        decision = interrupt(
            {
                "kind": "approval",
                "node": node.id,
                "prompt": node.prompt,
                "requiredApprovals": node.requiredApprovals,
                "approvalTimeoutSec": node.approvalTimeoutSec,
                "approvalTimeoutAction": node.approvalTimeoutAction,
                "rejectTarget": node.rejectTarget or "",
            }
        )

        approved = bool((decision or {}).get("approved"))
        comment = str((decision or {}).get("comment") or "")
        decided_by = str((decision or {}).get("decidedBy") or "")
        output_key = node.outputKey or node.id
        visits = {"visits": {node.id: 1}}

        await self.ops.finish_approval_step(
            self.run_id, node.id, approved, comment or ("已通过" if approved else "已驳回")
        )

        if not approved:
            await self.hub.emit(
                self.run_id,
                EventType.REJECTED,
                {
                    "node": node.id,
                    "comment": comment,
                    "decidedBy": decided_by,
                    "rejectTarget": node.rejectTarget or "",
                },
            )
            if not node.rejectTarget:
                raise RunRejected(comment)
            # 驳回打回：run 不终止，图沿 rejectTarget 这条隐式回边继续走。
            text = comment or "已驳回"
            note = f"【审批驳回】{text}"
            await self.ops.persist_message(
                self.run_id, self.conversation_id, node.id, note
            )
            return {
                "context": [{"role": "assistant", "content": note}],
                "upstream": {output_key: f"驳回意见：{text}"},
                "upstream_json": {},
                "usage": {},
                "decisions": {node.id: "rejected"},
                **visits,
            }

        text = comment or "已通过"
        await self.hub.emit(
            self.run_id,
            EventType.APPROVED,
            {"node": node.id, "comment": text, "decidedBy": decided_by},
        )
        await self.ops.persist_message(
            self.run_id, self.conversation_id, node.id, f"【审批意见】{text}"
        )

        return {
            "context": [{"role": "assistant", "content": f"【审批意见】{text}"}],
            "upstream": {output_key: text},
            "upstream_json": {},
            "usage": {},
            "decisions": {node.id: "approved"},
            **visits,
        }

    async def execute_interact(self, node: WorkflowNode, state: RunState) -> dict:
        """执行一个**用户交互**节点：给几个选项让用户选或自己填（V4.33）。

        与审批节点同构：``interrupt()`` 之前不能有副作用（恢复时会被重跑），
        事件与落库都放在之后。载荷里的 ``kind="interact"`` 让编排器知道这是
        「等你回答」而不是「等你审批」，并把选项一起发给前端。

        Args:
            node: 交互节点（``type=interact``）。
            state: 图状态；交互节点不读它。

        Returns:
            状态增量：用户答案进 ``upstream``（给人看的文本）与 ``upstream_json``
            （``{value,label,freeText}`` 结构化结果）。

        Raises:
            ValueError: 回答为空——接口层已经挡住，走到这里说明恢复载荷不对。
        """
        answer = interrupt(
            {
                "kind": "interact",
                "node": node.id,
                "prompt": node.prompt,
                "options": [option.model_dump() for option in node.options],
                "allowFreeText": bool(node.allowFreeText),
            }
        )
        payload = answer or {}
        value = str(payload.get("value") or "").strip()
        if not value:
            raise ValueError(f"交互节点 {node.id} 没有收到有效回答")
        label = str(payload.get("label") or "").strip() or value
        free_text = bool(payload.get("freeText"))
        answered_by = str(payload.get("answeredBy") or "")

        await self.ops.finish_interact_step(
            self.run_id, node.id, value, label, answered_by
        )

        if free_text:
            text = value
            note = f"【用户回答】{text}"
        else:
            text = label
            note = (
                f"【用户选择】{label}（{value}）"
                if label != value
                else f"【用户选择】{label}"
            )
        await self.hub.emit(
            self.run_id,
            EventType.INTERACT_ANSWERED,
            {
                "node": node.id,
                "value": value,
                "label": label,
                "freeText": free_text,
                "answeredBy": answered_by,
            },
        )
        await self.ops.persist_message(
            self.run_id, self.conversation_id, node.id, note
        )

        output_key = node.outputKey or node.id
        return {
            "context": [{"role": "assistant", "content": note}],
            "upstream": {output_key: text},
            "upstream_json": {
                output_key: {
                    "value": value,
                    "label": label,
                    "freeText": free_text,
                }
            },
            "usage": {},
            "visits": {node.id: 1},
        }

    async def execute_dispatcher(self, node: WorkflowNode, state: RunState) -> dict:
        """执行一个**调度**节点：让模型自己挑下一步去哪个节点或结束（V4.33）。

        调度节点和 agent 节点走同一条 LLM 调用路径（带工具、技能、重试），区别
        在两侧：

        - 进去之前：把「候选节点名单 + 必须输出 JSON」的指令合成节点级覆盖
          （``agentOverrides``），走既有的 response_format 机制——模型输出不合
          Schema 会被当成格式错误重试，而不是把一句散文当成路由结果；
        - 出来之后：把 ``next`` 写进 ``upstream_json``，由
          :func:`_make_dispatch_router` 读出并决定走哪条出边。

        Args:
            node: 调度节点（``type=dispatcher``）。
            state: 图状态。

        Returns:
            状态增量：调度结论进 ``upstream`` / ``upstream_json``，并写入上下文。

        Raises:
            ValueError: 模型给出的 ``next`` 不在候选名单里（Schema 的 enum 已经
                挡住，这里是兜底）。
        """
        agent = self.agents[node.agentCode]
        await self.hub.emit(
            self.run_id,
            EventType.NODE_START,
            {"node": node.id, "agentCode": node.agentCode, "model": agent.model},
        )
        await self.ops.set_current_node(self.run_id, node.id)

        rendered = self.definition.render_input(
            self.user_input,
            state["upstream"],
            state.get("upstream_json") or {},
        )
        result = await self.ops.run_with_retry(
            run_id=self.run_id,
            node=with_dispatcher_overrides(node, self.definition, self.agents),
            agent=agent,
            context=state["context"],
            rendered_input=rendered,
            user_input=self.user_input,
        )

        candidates = [
            edge.to for edge in self.definition.edges if edge.from_ == node.id
        ]
        raw = getattr(result, "json_value", None)
        decision = raw if isinstance(raw, dict) else {}
        nxt = str(decision.get("next") or "").strip()
        reason = str(decision.get("reason") or "").strip()
        if nxt.upper() == "END":
            nxt = "END"
        elif nxt not in candidates:
            raise ValueError(
                f"调度节点 {node.id} 给出的下一步 {nxt!r} 不在候选名单里："
                f"{'、'.join(candidates)}（或 END）"
            )

        output_key = node.outputKey or node.id
        if nxt == "END":
            text = f"结束流程（{reason}）" if reason else "结束流程"
        else:
            label = self._node_label(nxt)
            text = f"下一步 → {label}（{nxt}）"
            if reason:
                text += f"；理由：{reason}"

        await self.hub.emit(
            self.run_id,
            EventType.NODE_END,
            {
                "node": node.id,
                "outputKey": output_key,
                "agentCode": node.agentCode,
                "next": nxt,
            },
        )
        await self.ops.persist_message(
            self.run_id, self.conversation_id, node.agentCode, text
        )
        return {
            "context": [{"role": "assistant", "content": text}],
            "upstream": {output_key: text},
            "upstream_json": {output_key: {"next": nxt, "reason": reason}},
            "usage": dict(result.usage),
            "visits": {node.id: 1},
        }

    async def execute_parallel(self, node: WorkflowNode, state: RunState) -> dict:
        """执行一个**并行节点**（``type=parallel``，V4.34）。

        并行节点不调模型、不产出内容，只做控制流网关：分叉由它的多条无条件
        出边完成（``build_run_graph`` 逐条 ``add_edge``），汇聚由 LangGraph 的
        入边等待 + ``defer=True`` 完成。这里只负责发事件与记一次访问：

        - ``node_start`` / ``node_end``：前端能看到「流程经过了并行节点」；
        - ``visits``：和别的节点一样计次，环回超过 ``maxLoops`` 时同样被拦下。

        Args:
            node: 并行节点（``type=parallel``）。
            state: 图状态；并行节点不读它。

        Returns:
            状态增量：只记一次 ``visits``，不动 ``upstream`` / ``context``。
        """
        await self.hub.emit(
            self.run_id,
            EventType.NODE_START,
            {"node": node.id, "agentCode": "", "model": ""},
        )
        await self.ops.set_current_node(self.run_id, node.id)
        await self.hub.emit(
            self.run_id,
            EventType.NODE_END,
            {
                "node": node.id,
                "outputKey": node.outputKey or node.id,
                "agentCode": "",
            },
        )
        return {"visits": {node.id: 1}}

    def _node_label(self, node_id: str) -> str:
        """取节点展示名（label 为空时退回 id），只用于拼给用户看的调度说明。"""
        for item in self.definition.nodes:
            if item.id == node_id:
                return item.label or item.id
        return node_id

    def _check_visits(self, node: WorkflowNode, state: RunState) -> None:
        """检查该节点这一次访问是否超过 ``maxLoops``（V4.33）。

        在节点函数的**最开头**调用：此时 ``state["visits"]`` 还没算上这一次。
        对 interrupt 节点来说这段代码在恢复时会被重跑一遍，但检查是纯的（不写
        状态），重跑结果相同，不会重复计数。

        Raises:
            LoopLimitExceeded: 本次访问会超过 ``definition.maxLoops``。
        """
        count = int((state.get("visits") or {}).get(node.id, 0)) + 1
        if count > self.definition.maxLoops:
            raise LoopLimitExceeded(node.id, count, self.definition.maxLoops)

    def make_node_fn(self, node: WorkflowNode):
        """为一个 workflow 节点生成 LangGraph 节点函数（闭包绑住 ``node``）。"""

        async def _run(state: RunState) -> dict:
            """LangGraph 调用的入口，按节点类型分派。"""
            self._check_visits(node, state)
            if node.is_parallel:
                return await self.execute_parallel(node, state)
            if node.is_approval:
                return await self.execute_approval(node, state)
            if node.is_interact:
                return await self.execute_interact(node, state)
            if node.is_dispatcher:
                return await self.execute_dispatcher(node, state)
            return await self.execute_node(node, state)

        _run.__name__ = f"node_{node.id}"
        return _run


def build_run_graph(
    definition: WorkflowDefinition, runner: NodeRunner, checkpointer: Any | None = None
):
    """按 definition 连线，编译出本次 run 的执行图（V3：支持 DAG + 条件边）。

    两种连线方式，按节点分开处理：

    - **无条件出边**：逐条 ``add_edge``。多个出边就是并行分叉，多个入边就是汇聚
      ——LangGraph 会把入度已满足的节点放进同一个超步并发跑。
    - **条件出边**：整组交给 ``add_conditional_edges``，由路由函数逐条求值决定
      去哪儿。一条都不成立时返回 ``END``，否则这条分支会悬着不结束。

    同一节点的出边不会条件与无条件混用——那是 :func:`collect_graph_issues`
    在配置期就拒掉的，所以这里不用处理混合情况。

    **汇聚节点只跑一次（V4.34）**：LangGraph 默认把每条入边的一次写入都当成
    一次触发，两条分支长度不同时（a→b→c→join 与 a→e→join）join 会被触发两次。
    入度 ≥2 的节点因此用 ``add_node(..., defer=True)``：它的触发通道变成
    ``LastValueAfterFinish``，等这一波并行任务全部结束后才可用——两条分支都跑完
    后只触发一次，且两条产出都已在 state 里。

    节点名用 ``node.id``，它同时是事件里的 ``node`` 字段、``upstream`` 的键和
    ``run_step`` 的外键，用它当图节点名能让日志里的图和业务数据对得上。

    Args:
        definition: 已通过配置期校验的 workflow 定义。
        runner: 本次 run 的节点执行器。
        checkpointer: LangGraph 的状态存档（V3.1 人工审批用）。**只存图状态，
            不存对外事件**——事件仍然只由 run_event + Redis Stream 负责。

    Returns:
        编译好的 LangGraph，可 ``await graph.ainvoke(state, config)``。
    """
    builder = StateGraph(RunState)
    # 入度：汇聚节点（≥2 条入边）要 defer，等并行分支全部跑完只触发一次。
    indegree: dict[str, int] = {n.id: 0 for n in definition.nodes}
    for e in definition.edges:
        if e.to in indegree:
            indegree[e.to] += 1
    for node in definition.nodes:
        builder.add_node(
            node.id,
            runner.make_node_fn(node),
            defer=indegree[node.id] >= 2,
        )

    order = definition.topo_order()
    entry = definition.entry_id
    builder.add_edge(START, entry)

    outgoing: dict[str, list] = {n.id: [] for n in definition.nodes}
    for e in definition.edges:
        outgoing[e.from_].append(e)

    for node_id, edges in outgoing.items():
        node = definition.node_by_id(node_id)
        if node.is_dispatcher:
            # V4.33：调度节点——下一步由模型自己挑，出边只是候选名单。
            targets = [e.to for e in edges]
            builder.add_conditional_edges(
                node_id,
                _make_dispatch_router(node),
                [*targets, END],
            )
        elif node.is_approval and node.rejectTarget:
            # V4.33：驳回可打回的审批节点——驳回走隐式回边到 rejectTarget，
            # 批准则按常规出边走。
            targets = [e.to for e in edges]
            builder.add_conditional_edges(
                node_id,
                _make_approval_router(node, edges, runner.user_input),
                [node.rejectTarget, *targets, END],
            )
        elif not edges:
            # 链尾：没有下游边，直接结束。
            builder.add_edge(node_id, END)
        elif edges[0].when:
            targets = [e.to for e in edges]
            builder.add_conditional_edges(
                node_id,
                _make_router(edges, runner.user_input),
                [*targets, END],
            )
        else:
            # 无条件出边。逐条 add_edge 而非 add_edge(list)：后者是「全部满足才
            # 走」，前者才是并行分叉——两者语义完全相反，这里要的是后者。
            for target in edges:
                builder.add_edge(node_id, target.to)

    compiled = builder.compile(checkpointer=checkpointer)
    logger.info(
        "run 图已构建：entry=%s，%s 个节点，%s 条边（其中条件边 %s 条），拓扑序 %s",
        entry,
        len(order),
        len(definition.edges),
        sum(1 for e in definition.edges if e.when),
        " -> ".join(n.id for n in order),
    )
    return compiled


def _make_router(edges: list, user_input: str):
    """为一个节点的条件出边生成路由函数。

    路由函数在节点跑完之后被 LangGraph 调用，拿到最新 state，返回下一个节点名
    的列表。返回空列表会让图卡住，所以这里兜底成 ``[END]``——条件全不成立
    就是「这条路不用走了」，而不是出错。

    条件表达式在配置期已做过语法与变量校验（见
    :func:`collect_graph_issues`），运行期再抛
    :class:`~app.core.expr.ExprError` 就意味着校验漏了，让它原样冒泡比静默走
    else 分支好排查得多。

    V4.34：作用域多了 ``visits``（节点 id → 该节点本次 run 已执行的次数，
    含刚跑完的这一趟）——「循环到条件满足退出」靠它写次数上限，例如
    ``visits.review < 3``。
    """

    async def router(state: RunState) -> list[str]:
        """逐条求值出边条件，返回命中的下游节点。"""
        scope = {
            "upstream": state.get("upstream") or {},
            "user_input": user_input,
            "visits": state.get("visits") or {},
        }
        chosen = [e.to for e in edges if evaluate(e.when, scope)]
        return chosen if chosen else [END]

    return router


def _make_approval_router(node: WorkflowNode, edges: list, user_input: str):
    """为「驳回可打回」的审批节点生成路由函数（V4.33）。

    驳回 → 走隐式回边到 ``rejectTarget``；批准 → 与普通节点一样按出边走
    （无条件出边全走、条件出边逐条求值、没有出边就结束）。

    Args:
        node: 带 ``rejectTarget`` 的审批节点。
        edges: 该节点的出边列表（可能是空 / 无条件 / 条件边）。
        user_input: 本轮原始用户输入（条件边求值用）。

    Returns:
        供 ``add_conditional_edges`` 使用的异步路由函数。
    """
    conditional_router = _make_router(edges, user_input) if edges else None
    reject_target = node.rejectTarget

    async def router(state: RunState) -> list[str]:
        """按审批结论选下一站。"""
        if (state.get("decisions") or {}).get(node.id) == "rejected":
            return [reject_target]
        if conditional_router is None:
            return [END]
        if edges[0].when:
            return await conditional_router(state)
        return [edge.to for edge in edges]

    return router


def _make_dispatch_router(node: WorkflowNode):
    """为调度节点生成路由函数（V4.33）：读模型给出的 ``next``，映射到下一站。

    调度结论在 ``upstream_json[outputKey]`` 里（见 :meth:`NodeRunner.execute_dispatcher`）。
    ``next`` 为 ``END`` 或空 → 结束；其余必须是出边指向的节点（执行节点时已按
    候选名单校验过）。
    """
    key = node.outputKey or node.id

    async def router(state: RunState) -> list[str]:
        """按调度结论选下一站。"""
        decision = (state.get("upstream_json") or {}).get(key) or {}
        nxt = str(decision.get("next") or "").strip()
        if not nxt or nxt.upper() == "END":
            return [END]
        return [nxt]

    return router


#: 候选节点的「负责什么」最多带多少字（太长会把调度指令顶到上下文里没人看的地方）。
_CANDIDATE_HINT_CHARS = 60


def _first_line_hint(raw: str) -> str:
    """把一段文本压成一句说明：取首个非空行、去掉标题 / 列表符号、超长截断。

    Args:
        raw: 原始文本（节点 prompt 或 Agent 的 description）。

    Returns:
        压平后的一句话；没有可用内容时返回空串。
    """
    for line in (raw or "").splitlines():
        text = line.strip().lstrip("#").strip()
        text = text.lstrip("-*· ").strip()
        if not text:
            continue
        if len(text) > _CANDIDATE_HINT_CHARS:
            text = text[: _CANDIDATE_HINT_CHARS - 1] + "…"
        return text
    return ""


def _candidate_hint(target: WorkflowNode, agent: Any = None) -> str:
    """摘一句「这个候选负责什么」（V4.35）。

    调度模型要在一堆候选里挑一个，只有 id 与展示名时很容易派错活——尤其是
    展示名写得含糊（「处理」「下一步」）的时候。两个来源，先到先得：

    1. 候选节点的 ``prompt`` 首行——审批节点是审批说明、交互节点是提问、
       调度节点是调度策略，agent 节点写了也是它的活计说明；
    2. agent 型候选的 ``prompt`` 通常是空的（指令在 Agent 的 system prompt 上），
       这时退到 Agent 行的 ``description``（管理端「智能体」页上的那行简介）。

    Args:
        target: 候选节点。
        agent: 候选节点绑定的 Agent 行（没有就传 None / 空）。

    Returns:
        一句话说明；两个来源都没有内容时返回空串。
    """
    hint = _first_line_hint(target.prompt or "")
    if hint:
        return hint
    return _first_line_hint(str(getattr(agent, "description", "") or ""))


def _dispatch_instruction(
    node: WorkflowNode,
    definition: WorkflowDefinition,
    candidates: list[str],
    agents: dict[str, Any] | None = None,
) -> str:
    """拼调度节点的系统指令：候选节点名单 + 输出契约（V4.33，V4.35 补候选说明）。

    名单里带每个候选的展示名与角色（审批 / 交互 / 调度），V4.35 起再带一句
    「它负责什么」（:func:`_candidate_hint`，候选节点 prompt 首行，agent 型
    候选没写 prompt 时退到 Agent 行的 description），模型才知道该把活派给谁；
    ``Node.prompt`` 有内容时作为「调度说明」附上，用来写策略（例如「改稿优先
    交给 write，定稿才交给 format」）。

    Args:
        node: 调度节点。
        definition: 所属工作流定义（要读候选节点与目标节点的展示名）。
        candidates: 候选节点 id 列表（= 调度节点的出边目标）。
        agents: 本次 run 加载的 Agent 行（agentCode → Agent），用来给 agent
            型候选补一句 description；只做提示用，缺了不影响路由。
    """
    lines = [
        "【工作流调度】你是这条工作流的调度器：不要自己完成任务，"
        "只判断下一步应该交给哪个节点处理，或者直接结束流程。",
        "",
        "可选的下游节点（next 只能从下面这些候选里选**一个**，或填 END 表示结束）：",
    ]
    for candidate in candidates:
        target = definition.node_by_id(candidate)
        label = target.label or candidate
        if target.is_approval:
            role = "：人工审批节点"
        elif target.is_interact:
            role = "：向用户提问的交互节点"
        elif target.is_dispatcher:
            role = "：另一个调度节点"
        else:
            role = "：智能体节点"
        lines.append(f"- {candidate}（{label}）{role}")
        hint = _candidate_hint(target, (agents or {}).get(target.agentCode))
        if hint:
            lines.append(f"    它负责：{hint}")
    lines.append("- END：任务已经完成，或没有值得继续的节点")
    if node.prompt:
        lines.append("")
        lines.append(f"调度说明：{node.prompt}")
    lines.append("")
    lines.append(
        '只输出 JSON 对象：{"next": "<候选节点 id 或 END>", "reason": "<一句话说明理由>"}'
    )
    return "\n".join(lines)


def with_dispatcher_overrides(
    node: WorkflowNode,
    definition: WorkflowDefinition,
    agents: dict[str, Any] | None = None,
) -> WorkflowNode:
    """给调度节点合成一份「强制 JSON + 候选名单」的节点拷贝（V4.33）。

    不就地改节点：``definition`` 在同一次 run 的多个节点、多次循环之间共享，
    改它会互相串配置。合并规则与 ``agentOverrides`` 一致——节点自己写的覆盖
    照旧生效，只有 ``systemPrompt``（追加调度指令）、``responseFormat`` 与
    ``responseSchema`` 被调度语义接管（否则模型可能回一段散文，路由就无从谈起）。

    Args:
        node: 调度节点。
        definition: 所属工作流定义（要读候选节点与目标节点的展示名）。
        agents: 本次 run 加载的 Agent 行（agentCode → Agent）；V4.35 起用来给
            agent 型候选的「它负责」补一句 description。

    Returns:
        带合成 ``agentOverrides`` 的节点拷贝。
    """
    candidates = [edge.to for edge in definition.edges if edge.from_ == node.id]
    base = node.agentOverrides or AgentOverrides()
    instruction = _dispatch_instruction(node, definition, candidates, agents)
    merged_prompt = (
        f"{base.systemPrompt}\n\n{instruction}" if base.systemPrompt else instruction
    )
    schema = {
        "type": "object",
        "properties": {
            "next": {"type": "string", "enum": [*candidates, "END"]},
            "reason": {"type": "string"},
        },
        "required": ["next"],
    }
    overrides = base.model_copy(
        update={
            "systemPrompt": merged_prompt,
            "systemPromptMode": base.systemPromptMode or "append",
            "responseFormat": "json",
            "responseSchema": schema,
        }
    )
    return node.model_copy(update={"agentOverrides": overrides})


def recursion_limit(definition: WorkflowDefinition) -> int:
    """给 ``ainvoke`` 的 ``recursion_limit``。

    LangGraph 按「超步」计数。DAG 下每个节点最多跑一次，超步数不会超过节点数；
    V4.33 起允许受控的回路，同一节点最多跑 ``maxLoops`` 次，所以上界是
    ``节点数 × maxLoops``（再留 10 的余量）。

    真正先触发的一定是 :class:`LoopLimitExceeded`（它带「卡在哪个节点、跑了几次」
    的说明）——这里留足余量只是保证 LangGraph 的兜底不会抢在它前面抛一个
    没头没尾的 ``GraphRecursionError``。
    """
    return max(25, len(definition.nodes) * definition.maxLoops + 10)
