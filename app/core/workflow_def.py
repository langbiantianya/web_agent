"""Workflow definition 解析与校验（设计文档 §4.2 / §6.1）。

V3 起支持 **DAG + 条件边**：

- **无 ``when`` 的边**：无条件走。多个出边 = 并行分叉；多个入边 = 汇聚。
- **带 ``when`` 的边**：条件成立才走。表达式文法见 :mod:`app.core.expr`。

校验在**配置期**一次做完，不留到运行期：definition 是用户手写的，跑一半才发现
编排不了，前面的 token、钱和时间都已经花出去了。

刻意拒绝的图结构（理由见各自的方法 docstring）：

1. 不受控的环（既没有回路控制节点、也没有条件边）；
2. 从 entry 走不到的孤立节点（死配置，且会让图看起来比实际复杂）；
3. **入边里混了条件边的汇聚节点**——LangGraph 会等齐所有入边才触发汇聚节点，
   某个上游被条件跳过就会永远等不到（环路内部的回边不算入边，见
   :func:`_detect_fanin_shape`）。

V3.1 起节点有两种类型（见 :class:`NodeType`）：``agent``（默认，调模型）与
``approval``（人工审批，不调模型等人决策）。V4.33 再加两种：

- ``interact``：用户交互节点。挂起 run，给用户几个选项选或者让其自己填，答案
  作为该节点的产出进入 ``upstream``；
- ``dispatcher``：调度智能体。由模型自己判断下一步走哪个节点、或者直接结束。

V4.34 再加第五种：

- ``parallel``：并行节点（并行网关）。多条无条件出边 = 并行分叉（所有分支同时
  开始）；多条入边 = 并行汇聚（等所有分支跑完后**只执行一次**再继续）。同一节点
  可以既是汇聚又是分叉。

V4.33 起环不再一概拒绝：**环上有回路控制节点**（带 ``rejectTarget`` 的审批节点、
或调度节点）**或环上有 ``when`` 条件边**（「循环到条件满足退出」）就放行，由
``WorkflowDefinition.maxLoops`` 兜底——同一节点在一次 run 里最多执行 ``maxLoops``
次。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core import expr
from app.core.agent_response_format import ensure_valid_json_schema

_VAR_RE = re.compile(r"\{\{\s*([\w-]+(?:\.[\w-]+)*)\s*\}\}")


class NodeType(StrEnum):
    """节点类型（V3.1 起两种，V4.33 起四种，V4.34 起五种）。

    - ``AGENT``：调一个 Agent 产出文本。**默认值**，老 definition 不用改。
    - ``APPROVAL``：人工审批节点。不调模型，而是等人给决策；决策意见作为它的
      产出进入 ``upstream``，下游节点照常读。配了 ``rejectTarget`` 时，驳回不再
      终止 run，而是把驳回意见打回该节点重新处理。
    - ``INTERACT``：用户交互节点（V4.33）。挂起 run，向用户展示若干选项（也可
      自由填写），回答作为它的产出进入 ``upstream``。
    - ``DISPATCHER``：调度智能体（V4.33）。调一个 Agent 判断「下一步去哪个节点
      或结束」，它的出边是候选名单。
    - ``PARALLEL``：并行节点（V4.34）。不调模型，是控制流网关：多条无条件出边就是
      并行分叉（所有分支同时跑），多条入边就是并行汇聚（等所有分支跑完只执行
      一次再继续）。
    """

    AGENT = "agent"
    APPROVAL = "approval"
    INTERACT = "interact"
    DISPATCHER = "dispatcher"
    PARALLEL = "parallel"


class AgentOverrides(BaseModel):
    """工作流节点对 Agent 的临时覆盖（V4.15）。

    现代工作流里的同一个 Agent 往往要在不同步骤承担不同角色。与其复制多个
    Agent，节点可以在这里覆盖少量运行时字段；未填写的字段一律继承 Agent 自身
    的配置。``tools: []`` / ``skills: []`` 表示「这一步一个都不用」，与「未填 =
    继承」严格区分。

    ``systemPrompt`` 默认追加在基础提示词之后（``append``），保留 Agent 的
    基础角色；需要彻底换角色时显式写 ``systemPromptMode: "replace"``。
    """

    model_config = ConfigDict(extra="forbid")

    systemPrompt: str | None = Field(default=None, max_length=32_000)
    systemPromptMode: Literal["append", "replace"] | None = None
    model: str | None = Field(default=None, max_length=128)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    maxTokens: int | None = Field(default=None, ge=1, le=1_000_000)
    tools: list[str] | None = Field(default=None, max_length=200)
    skills: list[str] | None = Field(default=None, max_length=100)
    skillMode: Literal["eager", "progressive"] | None = None
    maxToolRounds: int | None = Field(default=None, ge=1, le=20)
    responseFormat: Literal["text", "json"] | None = None
    responseSchema: dict | None = None

    @field_validator("responseSchema")
    @classmethod
    def _check_response_schema(cls, v: dict | None) -> dict | None:
        """与 Agent 配置相同的 JSON 规模守卫与 Schema 语法校验。"""
        return ensure_valid_json_schema(v)


class NodeOption(BaseModel):
    """交互节点的一个可选项（V4.33）。

    ``value`` 是机器可读的答案（进 ``upstream``、被条件边引用），``label`` 是
    展示给用户的文案（留空时退回 ``value``），``description`` 是选项下方的一行
    补充说明。
    """

    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1, max_length=64)
    label: str = Field(default="", max_length=128)
    description: str = Field(default="", max_length=300)

    @field_validator("value")
    @classmethod
    def _value_not_blank(cls, v: str) -> str:
        """选项 value 不能只有空白：它是进 upstream 的答案，空白等于没选。

        Raises:
            ValueError: value 全是空白。
        """
        if not v.strip():
            raise ValueError("选项的 value 不能为空")
        return v


class WorkflowNode(BaseModel):
    """一个工作流节点。

    ``type`` 决定它到底是「调模型的节点」还是「等人审批的节点」。默认是
    ``agent``，所以 V1/V2/V3 的 definition 一行都不用改。
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    type: str = Field(default=NodeType.AGENT.value, max_length=16)
    # 展示用名称。运行期不读它（产出键仍取 outputKey 或 id），
    # 但画布上必须靠它区分两个同名的审批节点。
    label: str = Field(default="", max_length=128)
    agentCode: str = Field(default="", max_length=64)
    outputKey: str = Field(default="", max_length=64)
    # 审批节点上给审批人看的话；只有 type=approval 时才有意义
    prompt: str = Field(default="", max_length=2000)
    # 审批人数。**只支持 1**（见 ``_validate_node_shape`` 的说明）：每张审批单
    # 的审批人只能是会话 owner，而 (approval_id, decided_by) 上有唯一约束——
    # 第二个审批人不存在。会签（>1）凑不齐票，run 会永久停在 waiting 把会话
    # 锁死，所以不在保存期承诺一个兑现不了的能力。
    requiredApprovals: int = Field(default=1, ge=1, le=20)
    # 0 表示不超时。超时动作默认驳回归属于 fail-closed。
    approvalTimeoutSec: int = Field(default=0, ge=0, le=30 * 24 * 3600)
    approvalTimeoutAction: str = Field(default="reject", max_length=16)
    # --- V4.33：interact 节点 ---
    # 给用户看的选项（最多 12 个）。用户可以不选、自己填（见 allowFreeText）。
    options: list[NodeOption] = Field(default_factory=list, max_length=12)
    # 是否允许用户自己填答案；关掉后必须从 options 里挑一个。
    allowFreeText: bool = True
    # --- V4.33：approval 节点 ---
    # 被驳回时把驳回意见打回哪个节点处理。为空 = 驳回即终止整个 run。
    rejectTarget: str = Field(default="", max_length=64)
    # 仅 agent / dispatcher 节点可用；审批与交互节点不调模型，带覆盖位是配置错误。
    agentOverrides: AgentOverrides | None = None

    @model_validator(mode="after")
    def _validate_node_shape(self) -> WorkflowNode:
        """按类型校验字段组合。

        - ``agent`` / ``dispatcher`` 节点必须有 ``agentCode``——没有它就没法调模型；
        - ``approval`` 节点必须有 ``prompt``（审批人要看什么？）且**不能**有
          ``agentCode``：两套语义混在一个节点上，出问题时说不清是哪边生效；
        - ``interact`` 节点必须有 ``prompt``（问用户什么）、不能绑 Agent；关掉
          自由输入时必须至少给一个选项；
        - ``parallel`` 节点不调模型：不能有 ``agentCode`` / ``agentOverrides`` /
          ``prompt``，也不带任何类型专属字段；
        - 专属字段只能出现在对应的类型上（审批会签 / 超时 → approval；
          options / allowFreeText → interact；rejectTarget → approval）。乱填一律
          拒绝，而不是保存成功却在运行期被静默忽略。

        Raises:
            ValueError: 字段组合不合法。由 pydantic 包装为 ValidationError 上抛。
        """
        if self.type not in {t.value for t in NodeType}:
            raise ValueError(
                f"未知的节点类型 {self.type}；可用："
                f"{'、'.join(t.value for t in NodeType)}"
            )
        approval_fields_touched = (
            self.requiredApprovals != 1
            or self.approvalTimeoutSec != 0
            or self.approvalTimeoutAction != "reject"
        )
        if self.type in {NodeType.AGENT.value, NodeType.DISPATCHER.value}:
            if not self.agentCode:
                raise ValueError(
                    f"节点 {self.id} 是 {self.type} 类型，必须指定 agentCode"
                )
            if approval_fields_touched:
                raise ValueError(
                    f"节点 {self.id} 不是 approval 类型，不能配置审批会签或超时"
                )
            self._reject_foreign_fields(("options", "allowFreeText", "rejectTarget"))
            return self
        if self.type == NodeType.APPROVAL.value:
            if not self.prompt:
                raise ValueError(f"节点 {self.id} 是 approval 类型，必须写 prompt")
            if self.agentCode:
                raise ValueError(
                    f"节点 {self.id} 是 approval 类型，不能同时指定 agentCode"
                )
            if self.agentOverrides is not None:
                raise ValueError(
                    f"节点 {self.id} 是 approval 类型，不能配置 agentOverrides"
                )
            if self.approvalTimeoutAction not in {"reject", "approve"}:
                raise ValueError(
                    f"节点 {self.id} 的 approvalTimeoutAction 只支持 reject / approve"
                )
            if self.requiredApprovals != 1:
                # 会签在当前权限模型下**结构上不可达**：投票人只能是被授权会话的
                # 唯一 owner，而 (approval_id, decided_by) 上有唯一约束——第二个
                # 审批人不存在。允许配置会签，就是允许保存一条永远凑不齐票、run
                # 永久停在 waiting 的流程（会话此后每次发消息都会 409）。
                # 直接拒绝，不再承诺兑现不了的能力。
                raise ValueError(
                    f"节点 {self.id} 的 requiredApprovals 只支持 1："
                    "每条审批只有会话所有者本人可以决策，无法凑齐多人会签"
                )
            self._reject_foreign_fields(("options", "allowFreeText"))
            if self.rejectTarget and self.rejectTarget == self.id:
                raise ValueError(
                    f"节点 {self.id} 的 rejectTarget 不能指向自己：驳回会原地打转"
                )
            return self
        if self.type == NodeType.PARALLEL.value:
            if self.agentCode:
                raise ValueError(
                    f"节点 {self.id} 是 parallel 类型，不能同时指定 agentCode"
                )
            if self.agentOverrides is not None:
                raise ValueError(
                    f"节点 {self.id} 是 parallel 类型，不能配置 agentOverrides"
                )
            if self.prompt:
                raise ValueError(f"节点 {self.id} 是 parallel 类型，不能写 prompt")
            if approval_fields_touched:
                raise ValueError(
                    f"节点 {self.id} 不是 approval 类型，不能配置审批会签或超时"
                )
            self._reject_foreign_fields(
                ("options", "allowFreeText", "rejectTarget")
            )
            return self
        # 走到这里只剩 interact。
        if not self.prompt:
            raise ValueError(f"节点 {self.id} 是 interact 类型，必须写 prompt")
        if self.agentCode:
            raise ValueError(
                f"节点 {self.id} 是 interact 类型，不能同时指定 agentCode"
            )
        if self.agentOverrides is not None:
            raise ValueError(
                f"节点 {self.id} 是 interact 类型，不能配置 agentOverrides"
            )
        if approval_fields_touched:
            raise ValueError(
                f"节点 {self.id} 不是 approval 类型，不能配置审批会签或超时"
            )
        self._reject_foreign_fields(("rejectTarget",))
        if not self.allowFreeText and not self.options:
            raise ValueError(
                f"节点 {self.id} 关闭了自由输入，至少要配置一个选项"
            )
        values = [option.value for option in self.options]
        if len(values) != len(set(values)):
            raise ValueError(f"节点 {self.id} 的选项 value 有重复")
        return self

    def _reject_foreign_fields(self, names: tuple[str, ...]) -> None:
        """拒绝当前节点类型不该出现的专属字段。

        Raises:
            ValueError: 任一字段被填了。
        """
        messages = {
            "options": f"节点 {self.id} 不是 interact 类型，不能配置 options",
            "allowFreeText": (
                f"节点 {self.id} 不是 interact 类型，不能关闭 allowFreeText"
            ),
            "rejectTarget": (
                f"节点 {self.id} 不是 approval 类型，不能配置 rejectTarget"
            ),
        }
        for name in names:
            value = getattr(self, name)
            # allowFreeText 的默认值是 True，所以「被动过」的判据是它被关掉了。
            touched = value is not True if name == "allowFreeText" else bool(value)
            if touched:
                raise ValueError(messages[name])

    @property
    def is_approval(self) -> bool:
        """是否人工审批节点。"""
        return self.type == NodeType.APPROVAL.value

    @property
    def is_interact(self) -> bool:
        """是否用户交互节点（V4.33）。"""
        return self.type == NodeType.INTERACT.value

    @property
    def is_dispatcher(self) -> bool:
        """是否调度智能体节点（V4.33）。"""
        return self.type == NodeType.DISPATCHER.value

    @property
    def is_parallel(self) -> bool:
        """是否并行节点（V4.34）。"""
        return self.type == NodeType.PARALLEL.value

    @property
    def needs_agent(self) -> bool:
        """该节点是否要绑定并调用一个 Agent（agent 与 dispatcher）。"""
        return self.type in {NodeType.AGENT.value, NodeType.DISPATCHER.value}

    @property
    def key(self) -> str:
        """该节点产出的键——``upstream`` 里用它取值。

        没写 ``outputKey`` 时退回节点 id，与运行期 :attr:`WorkflowNode.output_key`
        的取法保持一致。
        """
        return self.outputKey or self.id


class WorkflowEdge(BaseModel):
    """一条边。``when`` 为空表示无条件边。

    ``from`` 是 Python 关键字，用 ``from_`` 作属性名并靠 alias 接住 JSON 里的
    ``from``——配置是给人写的，不该逼着写 ``from_``。
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: str = Field(alias="from")
    to: str
    when: str = Field(default="", max_length=200)


@dataclass(frozen=True)
class GraphIssue:
    """一条图结构问题，附带定位信息。

    ``message`` 与改造前 ``ValueError`` 的文本逐字一致——它是给管理员看的
    唯一文案来源，前端不另造说法。

    ``node_ids`` / ``edge_refs`` 让画布能把错误高亮到具体节点或边，
    而不是让用户在一句中文里自己找名字。
    """

    message: str
    node_ids: tuple[str, ...] = ()
    edge_refs: tuple[str, ...] = ()


def _edge_src(edge: dict) -> str:
    """取一条边的源点节点 id。

    ``WorkflowEdge`` 的源点字段叫 ``from_``、别名是 ``from``，而模型开了
    ``populate_by_name=True``——所以两种键 pydantic 都收。原始 payload 里
    两种键都可能出现，这里统一成一种读法，免得图校验和保存期对同一份数据
    得出不同结论。
    """
    return str(edge.get("from") or edge.get("from_") or "")


def collect_graph_issues(payload: dict) -> list[GraphIssue]:
    """收集 definition 的全部图结构问题。

    规则、检查顺序与错误文案与 ``WorkflowDefinition`` 校验期完全一致；
    区别只在于这里**收集全部**问题并带上定位，而不是遇到第一条就抛。

    这里是图结构规则的**唯一一份实现**：保存期的 ``WorkflowDefinition``
    校验与画布的实时校验都走它，不存在「运行期一套、校验端点一套」的
    分叉。

    输入是**任意**客户端 JSON，形状不一定对得上 definition：``nodes`` /
    ``edges`` 可能不是数组，元素可能不是对象，节点也可能没有 id。畸形部分
    由 :func:`_sanitize_payload` 挑出来单独报成 issue，剩下的才交给图规则
    ——图规则因此不必到处防着畸形输入，畸形部分也不会从错误列表里消失。
    """
    normalized, shape_issues = _sanitize_payload(payload)
    issues: list[GraphIssue] = list(shape_issues)
    ids = {n["id"] for n in normalized["nodes"]}
    entry = str(normalized.get("entry") or "")
    edges = normalized["edges"]

    for edge in edges:
        src = _edge_src(edge)
        dst = str(edge.get("to") or "")
        if src not in ids or dst not in ids:
            issues.append(
                GraphIssue(
                    message=f"edge 引用了不存在的节点：{src} -> {dst}",
                    node_ids=tuple(sorted({src, dst} - ids)),
                    edge_refs=(f"{src}->{dst}",),
                )
            )
    if entry and entry not in ids:
        issues.append(
            GraphIssue(
                message=f"entry 节点不存在：{entry}",
                node_ids=(entry,),
            )
        )

    issues.extend(_detect_cycle(normalized))
    issues.extend(_detect_orphans(normalized))
    issues.extend(_detect_fanin_shape(normalized))
    issues.extend(_detect_outgoing_mixed(normalized))
    issues.extend(_detect_control_node_edges(normalized))
    issues.extend(_detect_parallel_shape(normalized))
    issues.extend(_detect_reject_targets(normalized))
    issues.extend(_detect_condition_problems(normalized))
    issues.extend(_detect_template_problems(normalized))
    return issues


def _sanitize_payload(payload: dict) -> tuple[dict, list[GraphIssue]]:
    """把任意客户端 JSON 归一成图规则能安全处理的形状。

    ``collect_graph_issues`` 是校验端点唯一的规则来源，而它拿到的是**任意**
    客户端 JSON：``nodes`` / ``edges`` 可能不是数组，元素可能不是对象，节点
    也可能没有合法的字符串 id。

    畸形部分**单独报成 issue**而不是静默跳过——静默跳过会让畸形节点从错误
    列表里消失，用户以为图是干净的。

    模型路径（``WorkflowDefinition`` 构造出的实例）上 pydantic 已保证
    ``nodes`` / ``edges`` 都是对象数组、节点都带非空字符串 id，因此这里的每
    一项检查在模型路径上都是 no-op：产出的 issue 恒为空，归一后的
    ``nodes`` / ``edges`` 与输入逐元素相同。
    """
    issues: list[GraphIssue] = []

    if not isinstance(payload, dict):
        return {"nodes": [], "edges": []}, [
            GraphIssue(message="definition 必须是对象")
        ]

    raw_nodes = payload.get("nodes")
    if raw_nodes is None:
        raw_nodes = []
    elif not isinstance(raw_nodes, list):
        issues.append(GraphIssue(message="nodes 必须是数组"))
        raw_nodes = []

    raw_edges = payload.get("edges")
    if raw_edges is None:
        raw_edges = []
    elif not isinstance(raw_edges, list):
        issues.append(GraphIssue(message="edges 必须是数组"))
        raw_edges = []

    # 节点没有合法 id 就没法参与图结构计算：与其当成 id="None" 让两个缺 id 的
    # 节点互相顶替，不如单独报出来。
    nodes: list[dict] = []
    for index, node in enumerate(raw_nodes):
        if not isinstance(node, dict):
            issues.append(GraphIssue(message=f"nodes[{index}] 不是对象，已跳过"))
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id:
            issues.append(GraphIssue(message=f"nodes[{index}] 缺少合法 id，已跳过"))
            continue
        nodes.append(node)

    # 边的 from/to 缺失不影响安全：后面的「edge 引用了不存在的节点」规则会
    # 自然接手，不必在这里另立一条。
    edges: list[dict] = []
    for index, edge in enumerate(raw_edges):
        if not isinstance(edge, dict):
            issues.append(GraphIssue(message=f"edges[{index}] 不是对象，已跳过"))
            continue
        edges.append(edge)

    return {**payload, "nodes": nodes, "edges": edges}, issues


def _cycle_components(
    ids: list[str], adj: dict[str, list[str]]
) -> list[list[str]]:
    """求图里**真正成环**的强连通分量。

    只有满足下面两条之一的分量才算环：分量里有 ≥2 个节点（互相可达），或者
    单个节点带自环。其余分量都是拓扑序上正常的一段。

    环的**下游**不能算进来：那条路径上的节点入度同样不为零，但它们自己不在
    环上，把它们标红只会让人以为问题出在那儿。

    实现用迭代式 Kosaraju：递归版在大图上会把解释器栈打爆，definition 的
    节点数虽然通常不多，但校验端点的输入是任意客户端 JSON，不该赌这个。
    """
    order: list[str] = []
    visited: set[str] = set()
    for start in ids:
        if start in visited:
            continue
        visited.add(start)
        stack: list[tuple[str, int]] = [(start, 0)]
        while stack:
            node, index = stack[-1]
            followers = adj.get(node, [])
            if index < len(followers):
                nxt = followers[index]
                stack[-1] = (node, index + 1)
                if nxt not in visited:
                    visited.add(nxt)
                    stack.append((nxt, 0))
                continue
            order.append(node)
            stack.pop()

    reverse: dict[str, list[str]] = {i: [] for i in ids}
    for src, followers in adj.items():
        for dst in followers:
            reverse[dst].append(src)

    components: list[list[str]] = []
    assigned: set[str] = set()
    for start in reversed(order):
        if start in assigned:
            continue
        assigned.add(start)
        component: list[str] = []
        stack = [start]
        while stack:
            node = stack.pop()
            component.append(node)
            for nxt in reverse.get(node, []):
                if nxt not in assigned:
                    assigned.add(nxt)
                    stack.append(nxt)
        # 单点分量只有带自环才算环。
        if len(component) > 1 or component[0] in adj.get(component[0], []):
            components.append(component)
    return components


def _implicit_edges(payload: dict) -> list[tuple[str, str]]:
    """definition 里没写在 ``edges`` 里、但运行期真实存在的边（V4.33）。

    审批节点配了 ``rejectTarget`` 时，「驳回」这条路就是一条 审批节点 → 目标
    节点 的边。它不需要用户再手工连一条线（配置 rejectTarget 就够了），但图
    规则必须看见它：否则环检测要么把这条回路当成不存在的环，要么漏掉真正的环。

    Returns:
        ``(from, to)`` 列表；只含 ``type=approval`` 且 rejectTarget 非空的节点。
    """
    out: list[tuple[str, str]] = []
    for node in payload.get("nodes") or []:
        if str(node.get("type") or "agent") != NodeType.APPROVAL.value:
            continue
        target = str(node.get("rejectTarget") or "").strip()
        if target:
            out.append((str(node.get("id")), target))
    return out


def _loop_control_nodes(payload: dict) -> set[str]:
    """能合法制造回路的节点 id 集合（V4.33）。

    两种节点可以形成回路，且都有次数上限兜底（``WorkflowDefinition.maxLoops``）：

    - ``dispatcher``：由模型挑下一步，天然是 hub-and-spoke 的回路中心；
    - 带 ``rejectTarget`` 的 ``approval``：驳回把任务打回上游重做。
    """
    control: set[str] = set()
    for node in payload.get("nodes") or []:
        node_id = str(node.get("id"))
        node_type = str(node.get("type") or "agent")
        if node_type == NodeType.DISPATCHER.value:
            control.add(node_id)
        elif node_type == NodeType.APPROVAL.value and str(
            node.get("rejectTarget") or ""
        ).strip():
            control.add(node_id)
    return control


def _detect_cycle(payload: dict) -> list[GraphIssue]:
    """检测**不受控的**环（V4.33 起：经过回路控制节点的环放行；
    V4.34 起：环上有条件边 ``when`` 的「条件环」也放行）。

    拓扑排序必须能覆盖全部节点，否则执行顺序无法确定（还会触发
    ``recursion_limit``）。

    两类**有意为之**的回路是受控的，保存时不该拒绝（运行期都由 ``maxLoops``
    兜底——同一节点最多执行 ``maxLoops`` 次，超限抛 ``LoopLimitExceeded``）：

    - **回路控制节点**（:func:`_loop_control_nodes`）：审批驳回打回
      （``rejectTarget``）与调度智能体选下一步（``dispatcher``）；
    - **条件边**（V4.34）：「循环到条件满足退出」——环上至少有一条 ``when``
      条件边，由它决定这一轮要不要继续转。条件一直成立（或一直不成立却仍
      在环里）时，同样会在 ``maxLoops`` 处被拦下并明确报错。

    既没有回路控制节点、也没有条件边的环仍然拒绝：那是无条件死循环，配置上
    看不出停下来的条件。

    消息与改造前的 ``ValueError`` 文本逐字一致；定位信息（环上的节点与边）
    是 V4.8 新增的，画布靠它把红框画在环上，而不是整张图一起报错。
    """
    # 节点 id 去重：adj 是按 id 建键的字典，重复 id 若留在 ids 里会让
    # len(ids) 虚高。改造前这里用的是 {n.id for n in nodes}。
    ids = list(dict.fromkeys(str(n.get("id")) for n in payload.get("nodes") or []))
    adj: dict[str, list[str]] = {i: [] for i in ids}
    for edge in payload.get("edges") or []:
        src = _edge_src(edge)
        dst = str(edge.get("to") or "")
        if src in adj and dst in adj:
            adj[src].append(dst)
    # V4.33：驳回打回是隐式边（不在 edges 里），环检测必须看见它。
    for src, dst in _implicit_edges(payload):
        if src in adj and dst in adj:
            adj[src].append(dst)

    components = _cycle_components(ids, adj)
    if not components:
        return []
    control = _loop_control_nodes(payload)
    # V4.34：环上的条件边（when）——「循环到条件满足退出」的判据。
    conditional = {
        (_edge_src(edge), str(edge.get("to") or ""))
        for edge in payload.get("edges") or []
        if str(edge.get("when") or "").strip()
    }

    def _controlled(component: list[str]) -> bool:
        """这个环分量是否受控：有回路控制节点，或环上至少有一条条件边。"""
        members = set(component)
        if members & control:
            return True
        return any(src in members and dst in members for src, dst in conditional)

    # 只留下「环上既没有回路控制节点、也没有条件边」的分量——才是配置错误。
    uncontrolled = [
        component for component in components if not _controlled(component)
    ]
    if not uncontrolled:
        return []
    component_of = {
        node: index
        for index, component in enumerate(uncontrolled)
        for node in component
    }
    node_ids = tuple(sorted(component_of))
    edge_refs: list[str] = []
    seen_refs: set[str] = set()
    for edge in payload.get("edges") or []:
        src = _edge_src(edge)
        dst = str(edge.get("to") or "")
        # 只有同一分量内部的边才在环上；跨分量的边是两团环之间的路，不在环里。
        if component_of.get(src) is not None and component_of.get(src) == component_of.get(dst):
            ref = f"{src}->{dst}"
            # 用 set 记已见：列表成员判断在重复边多的大图上会退化成 O(E²)，
            # 而这条路径的输入是任意客户端 JSON，边上限只受请求体大小约束。
            if ref not in seen_refs:
                seen_refs.add(ref)
                edge_refs.append(ref)
    return [
        GraphIssue(
            message="definition 存在环，无法确定执行顺序",
            node_ids=node_ids,
            edge_refs=tuple(edge_refs),
        )
    ]


def _detect_orphans(payload: dict) -> list[GraphIssue]:
    """检测从 entry 走不到的孤立节点。

    孤立节点是最阴险的一种配置错误：保存不报错、图能编译，但那个节点永远
    不会被执行，用户却以为它在流程里。与其在运行日志里让人猜，不如在保存
    时直接指出来。

    消息与改造前的 ``ValueError`` 文本逐字一致。
    """
    ids = {str(n.get("id")) for n in payload.get("nodes") or []}
    if not ids:
        return []
    nodes = payload.get("nodes") or []
    entry = str(payload.get("entry") or "") or str(nodes[0].get("id"))
    adj: dict[str, list[str]] = {i: [] for i in ids}
    for edge in payload.get("edges") or []:
        src = _edge_src(edge)
        dst = str(edge.get("to") or "")
        if src in adj and dst in adj:
            adj[src].append(dst)
    seen = {entry}
    queue = [entry]
    while queue:
        cur = queue.pop()
        for nxt in adj.get(cur, []):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    orphans = ids - seen
    if orphans:
        return [
            GraphIssue(
                message=(
                    "以下节点从 entry 走不到（孤立节点）："
                    + "、".join(sorted(orphans))
                ),
                node_ids=tuple(sorted(orphans)),
            )
        ]
    return []


def _back_edges(ids: list[str], adj: dict[str, list[str]]) -> set[tuple[str, str]]:
    """找出图里的「回边」（指向 DFS 栈里祖先节点的边，V4.34）。

    回边是**循环**回到前面去的那条边，不是并行分支汇入汇聚节点的入边。判定
    汇聚节点形状时要把回边排除：循环体的首节点往往既有前驱的入口边、又有循环
    尾部的回边（还常带 ``when``），不排除就会被误判成「入边混条件边」。

    实现与 :func:`_cycle_components` 同为迭代式 DFS：递归版在大图上会把解释器
    栈打爆，而校验端点的输入是任意客户端 JSON。

    Returns:
        ``(src, dst)`` 集合；只含指向灰色（在栈上）节点的边。
    """
    white, gray, black = 0, 1, 2
    color = {i: white for i in ids}
    back: set[tuple[str, str]] = set()
    for start in ids:
        if color[start] != white:
            continue
        color[start] = gray
        stack: list[tuple[str, int]] = [(start, 0)]
        while stack:
            node, index = stack[-1]
            followers = adj.get(node, [])
            if index < len(followers):
                nxt = followers[index]
                stack[-1] = (node, index + 1)
                seen = color.get(nxt, black)
                if seen == white:
                    color[nxt] = gray
                    stack.append((nxt, 0))
                elif seen == gray:
                    back.add((node, nxt))
                continue
            color[node] = black
            stack.pop()
    return back


def _detect_fanin_shape(payload: dict) -> list[GraphIssue]:
    """检测汇聚节点入边混条件边。

    LangGraph 对多入边节点的处理是「等齐所有入边才触发」。若其中一条是
    条件边而这次没命中，汇聚节点就会永远等不到——run 静默地少跑一段，
    最后还以 done 收尾。

    例外是「所有入边都是条件边」：那就得靠运行期再判一次，超出本版范围，
    因此直接拒绝并说明怎么办。

    V4.34 起**环路内部的回边不计入入边**（:func:`_back_edges`）：循环体首节点
    的「入口边 + 环尾回边」是循环结构，不是并行汇聚。

    消息与改造前的 ``ValueError`` 文本逐字一致。
    """
    ids = list(dict.fromkeys(str(n.get("id")) for n in payload.get("nodes") or []))
    adj: dict[str, list[str]] = {i: [] for i in ids}
    for edge in payload.get("edges") or []:
        src = _edge_src(edge)
        dst = str(edge.get("to") or "")
        if src in adj and dst in adj:
            adj[src].append(dst)
    back = _back_edges(ids, adj)

    incoming: dict[str, list[dict]] = {i: [] for i in ids}
    for edge in payload.get("edges") or []:
        src = _edge_src(edge)
        dst = str(edge.get("to") or "")
        if dst in incoming and (src, dst) not in back:
            incoming[dst].append(edge)
    issues: list[GraphIssue] = []
    for node_id, edges in incoming.items():
        if len(edges) < 2:
            continue
        conditional = [e for e in edges if e.get("when")]
        if not conditional:
            continue
        refs = tuple(
            f"{_edge_src(e)}->{node_id}" for e in conditional
        )
        if len(conditional) < len(edges):
            bad = "、".join(f"{_edge_src(e)} --when--> {node_id}" for e in conditional)
            issues.append(
                GraphIssue(
                    message=(
                        f"节点 {node_id} 是汇聚节点（{len(edges)} 条入边），"
                        f"但入边里混了条件边（{bad}）：条件不成立时它会永远等不到。"
                        f"请把入边全部改成无条件边，或让条件节点直接连到 {node_id} 的下游。"
                    ),
                    node_ids=(node_id,),
                    edge_refs=refs,
                )
            )
        else:
            issues.append(
                GraphIssue(
                    message=(
                        f"节点 {node_id} 的 {len(edges)} 条入边全是条件边："
                        f"本版不支持「多条条件边汇聚到同一节点」，请改成无条件汇聚。"
                    ),
                    node_ids=(node_id,),
                    edge_refs=refs,
                )
            )
    return issues


def _detect_outgoing_mixed(payload: dict) -> list[GraphIssue]:
    """检测同一节点出边混用条件与无条件。

    混用时「无条件那部分到底还走不走」要靠读者自己推断，语义不明确；
    LangGraph 虽然能跑，但排查起来很痛苦。明确二选一更好。

    消息与改造前的 ``ValueError`` 文本逐字一致。
    """
    outgoing: dict[str, list[dict]] = {}
    for edge in payload.get("edges") or []:
        outgoing.setdefault(_edge_src(edge), []).append(edge)
    issues: list[GraphIssue] = []
    for node_id, edges in outgoing.items():
        conditional = [e for e in edges if e.get("when")]
        if conditional and len(conditional) < len(edges):
            issues.append(
                GraphIssue(
                    message=(
                        f"节点 {node_id} 的出边里条件边与无条件边混用："
                        f"请统一成「全无条件（并行）」或「全条件（分支）」。"
                    ),
                    node_ids=(node_id,),
                )
            )
    return issues


def _detect_control_node_edges(payload: dict) -> list[GraphIssue]:
    """调度节点的出边形状（V4.33）。

    调度节点「下一步去哪儿」由模型决定，它的出边只是**候选名单**：

    - 一条出边都没有 → 这个节点只会结束流程，当作配置错误拦下；
    - 出边上写 ``when`` → 与「模型自己判断」语义打架（条件成立也没用，轮到
      谁走是模型说了算），提示改成无条件出边。
    """
    nodes = payload.get("nodes") or []
    ids = {str(n.get("id")) for n in nodes}
    outgoing: dict[str, list[dict]] = {}
    for edge in payload.get("edges") or []:
        outgoing.setdefault(_edge_src(edge), []).append(edge)
    issues: list[GraphIssue] = []
    for node in nodes:
        if str(node.get("type") or "agent") != NodeType.DISPATCHER.value:
            continue
        node_id = str(node.get("id"))
        edges = [
            edge
            for edge in outgoing.get(node_id, [])
            if str(edge.get("to") or "") in ids
        ]
        if not edges:
            issues.append(
                GraphIssue(
                    message=(
                        f"调度节点 {node_id} 至少要有一条出边作为候选下一步："
                        f"把模型可能派活给的节点都连出去，否则它只能结束流程。"
                    ),
                    node_ids=(node_id,),
                )
            )
            continue
        bad = [edge for edge in edges if edge.get("when")]
        if bad:
            issues.append(
                GraphIssue(
                    message=(
                        f"调度节点 {node_id} 的出边不能写 when：下一步由模型自己判断，"
                        f"请把所有候选节点连成无条件出边。"
                    ),
                    node_ids=(node_id,),
                    edge_refs=tuple(
                        f"{node_id}->{edge.get('to')}" for edge in bad
                    ),
                )
            )
    return issues


def _detect_parallel_shape(payload: dict) -> list[GraphIssue]:
    """并行节点（``parallel``，V4.34）的连线形状。

    ``parallel`` 是不调模型的控制流网关：

    - **分叉**：≥2 条无条件出边 → 所有分支同时开始；
    - **汇聚**：≥2 条入边 → 等所有分支跑完只执行一次再继续；
    - 同一个节点可以既是汇聚又是分叉（先汇合再分流）。

    判据：**至少 2 条入边（汇聚）或至少 2 条无条件出边（分叉）**。只有一进
    一出的并行节点什么也不做，留在图里只会让人误以为有并行。

    出边仍然可以写 ``when``（例如汇聚之后按条件决定「继续循环」还是「退出」），
    但那时它不再是分叉：同一条节点的出边里条件边与无条件边不能混用，这条由
    :func:`_detect_outgoing_mixed` 统一管。入边里混条件边由
    :func:`_detect_fanin_shape` 负责（汇聚等不到缺席的分支），这里都不重复报。
    """
    nodes = payload.get("nodes") or []
    ids = {str(n.get("id")) for n in nodes}
    outgoing: dict[str, list[dict]] = {}
    incoming_count: dict[str, int] = {}
    for edge in payload.get("edges") or []:
        src = _edge_src(edge)
        dst = str(edge.get("to") or "")
        outgoing.setdefault(src, []).append(edge)
        if dst in ids:
            incoming_count[dst] = incoming_count.get(dst, 0) + 1
    issues: list[GraphIssue] = []
    for node in nodes:
        if str(node.get("type") or "agent") != NodeType.PARALLEL.value:
            continue
        node_id = str(node.get("id"))
        edges = [
            edge
            for edge in outgoing.get(node_id, [])
            if str(edge.get("to") or "") in ids
        ]
        fork_edges = [
            edge for edge in edges if not str(edge.get("when") or "").strip()
        ]
        in_count = incoming_count.get(node_id, 0)
        if len(fork_edges) < 2 and in_count < 2:
            issues.append(
                GraphIssue(
                    message=(
                        f"并行节点 {node_id} 至少要连出 2 条无条件出边（并行分叉）"
                        f"或接入 2 条入边（并行汇聚）；当前 {len(edges)} 条出边、"
                        f"{in_count} 条入边，起不到并行作用。"
                    ),
                    node_ids=(node_id,),
                )
            )
    return issues


def _detect_reject_targets(payload: dict) -> list[GraphIssue]:
    """审批节点 ``rejectTarget`` 的引用校验（V4.33）。

    指向不存在的节点等于驳回时找不到该回哪儿；指向自己则是原地打转。两条都
    在保存时拦下，而不是等到真有人点了「驳回」才炸。
    """
    ids = {str(n.get("id")) for n in payload.get("nodes") or []}
    issues: list[GraphIssue] = []
    for node in payload.get("nodes") or []:
        if str(node.get("type") or "") != NodeType.APPROVAL.value:
            continue
        node_id = str(node.get("id"))
        target = str(node.get("rejectTarget") or "").strip()
        if not target:
            continue
        if target == node_id:
            issues.append(
                GraphIssue(
                    message=(
                        f"节点 {node_id} 的 rejectTarget 不能指向自己："
                        f"驳回会原地打转"
                    ),
                    node_ids=(node_id,),
                )
            )
        elif target not in ids:
            issues.append(
                GraphIssue(
                    message=(
                        f"节点 {node_id} 的 rejectTarget 指向不存在的节点："
                        f"{target}"
                    ),
                    node_ids=(node_id,),
                )
            )
    return issues


def _detect_condition_problems(payload: dict) -> list[GraphIssue]:
    """检测 when 表达式的语法错误与未知变量。

    变量校验是这里最有价值的一条：``upstream.plan`` 里 ``plan`` 拼错、或引用了
    一个已被删掉的节点，表达式照样能通过语法检查，运行期只会安静地求值成
    ``None`` → 条件为假 → **走错分支**。分支选错不会有任何报错，只会在生产里
    表现为「为什么走了 else 分支」，所以这类错误必须挡在保存时。

    语法只认三种写法：``user_input``、``upstream.<outputKey>`` 与
    ``visits.<节点id>``（V4.34：该节点本次 run 已执行的次数，「循环到条件满足
    退出」用得上）。刻意**不**放行裸 ``plan``：求值期的 scope 只有这三个根
    （见 run_graph 的路由函数），裸名会求值成 ``None``；而放行它还会引出
    「某个节点恰好叫 ``user_input``」这类遮蔽问题。与其留一个静默为假的写法，
    不如保存时直接告诉正确写法。

    消息与改造前的 ``ValueError`` 文本逐字一致。
    """
    keys = {
        str(n.get("outputKey") or n.get("id"))
        for n in payload.get("nodes") or []
    }
    node_ids = {str(n.get("id")) for n in payload.get("nodes") or []}
    issues: list[GraphIssue] = []
    for edge in payload.get("edges") or []:
        when = str(edge.get("when") or "")
        if not when:
            continue
        src = _edge_src(edge)
        dst = str(edge.get("to") or "")
        ref = f"{src}->{dst}"
        where = f"边 {src} -> {dst}"
        try:
            expr.check_syntax(when)
        except expr.ExprError as exc:
            issues.append(
                GraphIssue(
                    message=f"{where} 的 when 表达式有语法错误：{exc}",
                    node_ids=(src, dst),
                    edge_refs=(ref,),
                )
            )
            continue
        for path in expr.variables(when):
            if path[0] == "user_input":
                continue
            if path[0] == "visits":
                # V4.34：循环计数——visits.<节点 id> 只有一层（节点 id 本身）。
                if len(path) > 2:
                    issues.append(
                        GraphIssue(
                            message=(
                                f"{where} 的 when 里的 visits 只支持一层："
                                f"请写成 visits.<节点id>"
                            ),
                            node_ids=(src, dst),
                            edge_refs=(ref,),
                        )
                    )
                    break
                if len(path) == 2 and path[1] not in node_ids:
                    issues.append(
                        GraphIssue(
                            message=(
                                f"{where} 的 when 引用了不存在的节点计数 "
                                f"visits.{path[1]}；本图可用的节点 id："
                                f"{'、'.join(sorted(node_ids))}"
                            ),
                            node_ids=(src, dst),
                            edge_refs=(ref,),
                        )
                    )
                    break
                continue
            if path[0] != "upstream":
                hint = f"；请写成 upstream.{path[0]}" if path[0] in keys else ""
                issues.append(
                    GraphIssue(
                        message=(
                            f"{where} 的 when 引用了未知变量 {path[0]}{hint}；"
                            f"可用：user_input、upstream.<outputKey>、"
                            f"visits.<节点id>"
                        ),
                        node_ids=(src, dst),
                        edge_refs=(ref,),
                    )
                )
                break
            if len(path) == 1:
                continue
            if path[1] not in keys:
                issues.append(
                    GraphIssue(
                        message=(
                            f"{where} 的 when 引用了不存在的 upstream.{path[1]}；"
                            f"本图可用的 outputKey：{'、'.join(sorted(keys))}"
                        ),
                        node_ids=(src, dst),
                        edge_refs=(ref,),
                    )
                )
                break
    return issues


def _detect_template_problems(payload: dict) -> list[GraphIssue]:
    """检测 inputTemplate 里的变量与 JSON 字段路径。

    允许的写法：

    - ``{{user_input}}``：本次用户输入；
    - ``{{upstream}}``：全部上游产出拼成的 Markdown 摘要；
    - ``{{<outputKey>}}`` / ``{{upstream.<outputKey>}}``：某个上游节点的原始文本；
    - ``{{upstream.<outputKey>.<field>...}}``：某个 JSON 上游节点的结构化字段。

    模板路径只做静态的 outputKey 校验；字段是否存在取决于运行期模型的实际
    输出，所以字段名不在保存时判断。未知根变量仍会在保存时拦下——运行期对
    未知变量原样保留，代价是 ``{{pan}}`` 会原封不动发给模型，看起来像模型
    在胡说。
    """
    template = str(payload.get("inputTemplate") or "")
    if not template:
        return []
    keys = {
        str(n.get("outputKey") or n.get("id")) for n in payload.get("nodes") or []
    }
    used = sorted(set(_VAR_RE.findall(template)))
    unknown: list[str] = []
    wrong_shape = ""
    for path in used:
        if path in {"user_input", "upstream"}:
            continue
        parts = path.split(".")
        if parts[0] == "user_input":
            wrong_shape = (
                f"inputTemplate 里的 {{{{{path}}}}} 不支持子字段访问；"
                f"请直接写 {{{{user_input}}}}"
            )
            break
        if parts[0] == "upstream":
            if len(parts) >= 2 and parts[1] in keys:
                continue
            unknown.append(path)
            continue
        if len(parts) == 1:
            if path not in keys:
                unknown.append(path)
            continue
        if parts[0] in keys:
            wrong_shape = (
                f"inputTemplate 里的 {{{{{path}}}}} 写法不受支持；"
                f"上游 JSON 字段请写成 {{{{upstream.{path}}}}}"
            )
            break
        unknown.append(path)
    if wrong_shape:
        return [GraphIssue(message=wrong_shape)]
    if unknown:
        available = "、".join(sorted(keys)) or "（本图暂无上游产出）"
        syntax_hint = "JSON 字段写 {{upstream.<outputKey>.<field>}}"
        return [
            GraphIssue(
                message=(
                    f"inputTemplate 引用了未知变量：{'、'.join(unknown)}；"
                    f"可用：user_input、upstream、{available}；{syntax_hint}"
                )
            )
        ]
    return []


class WorkflowDefinition(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    entry: str = Field(default="", description="入口节点 id；为空时取第一个节点")
    nodes: list[WorkflowNode] = Field(min_length=1)
    edges: list[WorkflowEdge] = Field(default_factory=list)
    inputTemplate: str = Field(
        default="用户问题：{{user_input}}\n上游产出：{{upstream}}"
    )
    # V4.33：环回上限。同一节点在一次 run 里最多执行几次——驳回打回重做、调度
    # 智能体来回派活都靠它兜底。超限时 run 以 error 终止并说明卡在哪个节点。
    maxLoops: int = Field(default=3, ge=1, le=20)

    @field_validator("nodes")
    @classmethod
    def _unique_node_ids(cls, v: list[WorkflowNode]) -> list[WorkflowNode]:
        """校验节点 id 不重复。

        id 是 ``upstream`` 键、事件里的 ``node`` 字段和 step 记录的外键，重复
        会让同一份上游产出被两个节点静默覆盖，属于配置期就该拦下的错。

        Raises:
            ValueError: 存在重复 id。由 pydantic 包装为 ValidationError 上抛。
        """
        ids = [n.id for n in v]
        if len(ids) != len(set(ids)):
            raise ValueError("节点 id 重复")
        return v

    @model_validator(mode="after")
    def _validate_graph(self) -> WorkflowDefinition:
        """model 级校验：一次把「这张图能不能跑」判干净。

        规则实现在 :func:`collect_graph_issues` 里——**只有一份**。
        这里只负责把它转成 pydantic 能包住的 ``ValueError``，且消息文本与
        改造前逐字一致，既有测试断言不需要改。

        Raises:
            ValueError: 图结构有问题。由 pydantic 包装为 ValidationError 上抛。
        """
        payload = self.model_dump(by_alias=True, exclude_none=True)
        issues = collect_graph_issues(payload)
        if issues:
            raise ValueError(issues[0].message)
        return self

    @property
    def entry_id(self) -> str:
        """入口节点 id：显式 ``entry`` 优先，否则取 ``nodes`` 的第一个。

        用 ``nodes[0]`` 而不是拓扑序的起点，是为了让「不写 entry 的单节点 /
        单节点流水线」保持定义即执行的直觉顺序。
        """
        return self.entry or self.nodes[0].id
    def node_by_id(self, node_id: str) -> WorkflowNode:
        """按 id 找节点。

        线性流程节点数很少，顺序遍历比建索引更简单，也不必担心索引与 nodes 的
        同步。

        Raises:
            KeyError: id 不存在。调用方是已经过 ``_validate_graph`` 校验的内部
                路径，理论上不可达。
        """
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise KeyError(node_id)

    def _topo_order(self) -> list[WorkflowNode]:
        """Kahn 拓扑排序，返回节点执行顺序。

        同层按 ``nodes`` 里的**声明顺序**排（``declared`` 映射），而不是按 id
        或 set 的迭代顺序——前者让「配置里怎么写就怎么执行」可预期、可复现，
        后者随 hash 随机化漂移。

        DAG 下同层会有多个节点（并行分支），它们的**相对**先后由声明顺序决定，
        但它们会被 LangGraph 放进同一个超步并发跑，实际不构成先后。

        条件边在拓扑序里和普通边一视同仁：它决定了「最坏情况下会经过哪些节点」，
        这是 ``recursion_limit`` 需要的上界。
        """
        ids = {n.id for n in self.nodes}
        indeg: dict[str, int] = {i: 0 for i in ids}
        adj: dict[str, list[str]] = {i: [] for i in ids}
        for e in self.edges:
            adj[e.from_].append(e.to)
            indeg[e.to] += 1

        # Kahn 算法；同层按 definition 中的声明顺序，保证执行顺序稳定可预期
        declared = {n.id: i for i, n in enumerate(self.nodes)}
        ready = sorted((i for i, d in indeg.items() if d == 0), key=declared.get)
        out: list[WorkflowNode] = []
        while ready:
            cur = ready.pop(0)
            out.append(self.node_by_id(cur))
            for nxt in adj[cur]:
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    ready.append(nxt)
                    ready.sort(key=declared.get)
        # V4.33：图里允许受控的回路（驳回打回 / 调度派活），此时 Kahn 排不进环上
        # 的节点。把剩下的按声明顺序补在末尾，保证返回值覆盖全部节点——它只用于
        # 日志与「最坏会经过哪些节点」的估算，不需要是同一条真实执行路径。
        if len(out) < len(self.nodes):
            placed = {node.id for node in out}
            out.extend(node for node in self.nodes if node.id not in placed)
        return out

    def topo_order(self) -> list[WorkflowNode]:
        """公开的拓扑序。

        V1/V2 的 ``linear_order()`` 在名字和语义上都只适用于「一条链」，V3 支持
        DAG 之后继续用它会误导（调用方多半以为返回的就是真实执行顺序，而 DAG
        下并行分支并没有唯一顺序），所以改名。旧名字已移除——留一个会抛
        ``ValueError`` 的空壳只会让调用方以为是图非法。
        """
        return self._topo_order()

    def template_vars(self) -> set[str]:
        """收集 ``inputTemplate`` 里用到的全部变量/字段路径。

        由 :func:`collect_graph_issues` 在保存时消费：``user_input`` /
        ``upstream`` 是保留变量，其余单段名字必须落在某个节点的 outputKey 上；
        ``upstream.<outputKey>.<field>`` 则只校验 outputKey，字段是否存在要等
        运行期模型输出。
        """
        return set(_VAR_RE.findall(self.inputTemplate))

    def render_input(
        self,
        user_input: str,
        upstream: dict[str, Any],
        upstream_json: dict[str, Any] | None = None,
    ) -> str:
        """渲染 inputTemplate。

        可用写法：

        - ``{{user_input}}``：本次用户输入；
        - ``{{upstream}}``：上游产出的 Markdown 摘要（按 outputKey 分块）；
        - ``{{outputKey}}`` / ``{{upstream.outputKey}}``：**逐个**上游产出的
          原始文本，例如 ``{{left_out}}``；
        - ``{{upstream.outputKey.field.nested}}``：JSON 上游节点的结构化字段。
          支持对象键与数组下标（如 ``{{upstream.items.0.name}}``），对象/数组
          会以格式化 JSON 文本渲染，字符串去掉引号，数字/布尔/null 按 JSON 字面量。

        第三类是 DAG 下的刚需：并行分支同时产出多份内容，用 ``{{upstream}}``
        一把全塞进 prompt 的话，模型分不清哪段对应哪个分支。第四类让 JSON
        输出不必再整段以原始字符串塞给下游。

        未知变量或缺失字段保持原样（交给 :func:`render_template` 的既定行为）
        而不是替换成空串——拼错的名字要能一眼看出来，静默抹掉只会得到一个
        莫名其妙少了一段 prompt。保存期的 ``collect_graph_issues`` 会把未知
        outputKey 挡在前面；字段名是否真的存在只能在运行期发现。
        """
        structured = upstream_json or {}

        def _resolve(path: str) -> Any:
            """解析一个模板路径；不存在时返回哨兵。"""
            parts = path.split(".")
            if parts == ["user_input"]:
                return user_input
            if parts == ["upstream"]:
                return _render_upstream(upstream)
            if parts[0] == "upstream":
                if len(parts) < 2 or parts[1] not in upstream:
                    return _MISSING
                key = parts[1]
                if len(parts) == 2:
                    return upstream[key]
                if key not in structured:
                    return _MISSING
                return _lookup_template_path(structured[key], parts[2:])
            if len(parts) == 1 and parts[0] in upstream:
                return upstream[parts[0]]
            return _MISSING

        return _render_template_with(self.inputTemplate, _resolve)


_MISSING = object()


def _lookup_template_path(root: Any, parts: list[str]) -> Any:
    """按路径从 JSON 值中取值；任何一段缺失都返回 ``_MISSING``。"""
    current = root
    for part in parts:
        if isinstance(current, dict):
            if part not in current:
                return _MISSING
            current = current[part]
            continue
        if isinstance(current, list):
            if not part.isdigit():
                return _MISSING
            index = int(part)
            if index >= len(current):
                return _MISSING
            current = current[index]
            continue
        return _MISSING
    return current


def _format_template_value(value: Any) -> str:
    """把模板值转成 prompt 文本：字符串原样，其余值保留 JSON 语义。"""
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value, ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False, indent=2)


def _render_template_with(template: str, resolver: Callable[[str], Any]) -> str:
    """用路径解析回调替换模板变量；未命中的占位符原样保留。"""
    def _sub(match: re.Match[str]) -> str:
        """命中一个 ``{{ path }}`` 时调用解析器。"""
        value = resolver(match.group(1))
        if value is _MISSING:
            return match.group(0)
        return _format_template_value(value)

    return _VAR_RE.sub(_sub, template)


def _render_upstream(upstream: dict[str, Any]) -> str:
    """把上游产出拼成给模型看的一段 Markdown 摘要。

    上游为空时返回「（无）」而不是空串——空模板会渲染成 ``上游产出：`` 后面紧跟
    下一行，模型容易误判成格式错乱，反而影响输出。

    按标题分块（``## key``）而非裸拼接：多个上游节点产出混在一起时，模型很难
    分清哪段是谁说的。
    """
    if not upstream:
        return "（无）"
    lines = [
        f"## {key}\n{_format_template_value(value)}"
        for key, value in upstream.items()
    ]
    return "\n\n".join(lines)


def render_template(template: str, variables: dict[str, Any]) -> str:
    """把 ``{{ path }}`` 替换为变量值，未知变量保持原样。

    既支持同级的 ``{{name}}``，也支持从字典/列表里按点号取值的
    ``{{a.b.0.c}}``——后者在 :meth:`WorkflowDefinition.render_input` 里还有
    ``upstream.<outputKey>.<field>`` 的语义包装。
    """
    def _resolve(path: str) -> Any:
        """先按完整键命中，再按点号路径逐层取值。"""
        if path in variables:
            return variables[path]
        if "." in path:
            return _lookup_template_path(variables, path.split("."))
        return _MISSING

    return _render_template_with(template, _resolve)
