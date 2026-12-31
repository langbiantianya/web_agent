"""会话 / 消息 / run 相关 schema。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORMBase


# --------------------------------------------------------------- conversation


class ConversationCreate(BaseModel):
    """创建会话的请求体。

    入口二选一（V4.14）：

    - ``workflow_code``：直接按工作流开会话（历史行为，客户端验证台走这条）；
    - ``agent_code``：按**智能体**开会话——智能体绑定了默认编排（
      ``agent.workflow_code``）就绑定到那条工作流。

    两者必须正好给一个：都给说不清听谁的，都不给则没有可跑的编排。
    """

    session_id: str | None = Field(default=None, max_length=64)
    workflow_code: str | None = Field(default=None, min_length=1, max_length=64)
    agent_code: str | None = Field(default=None, min_length=1, max_length=64)
    title: str = Field(default="", max_length=255)

    @model_validator(mode="after")
    def _exactly_one_entry(self) -> ConversationCreate:
        """``workflow_code`` 与 ``agent_code`` 必须二选一。

        Raises:
            ValueError: 两个都给或都没给。
        """
        if bool(self.workflow_code) == bool(self.agent_code):
            raise ValueError("workflow_code 与 agent_code 必须二选一")
        return self


class ConversationOut(ORMBase):
    id: int
    session_id: str
    workflow_id: int
    title: str
    status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


# ------------------------------------------------------------------- message


class SendMessageIn(BaseModel):
    # 长度上限：提示词是要整段送进模型的，无上限的话一条 5 MB 的消息会被完整
    # 受理——进内存、落库、送 LLM。2 万字对正常提示词绰绰有余。
    content: str = Field(min_length=1, max_length=20_000)


class SendMessageOut(BaseModel):
    run_id: int
    stream_url: str
    conversation_id: int
    status: str = "pending"


class MessageOut(ORMBase):
    id: int
    conversation_id: int
    run_id: int | None = None
    agent_code: str | None = None
    role: str
    content: str | None = None
    status: str
    token_count: int = 0
    created_at: datetime | None = None


class ActiveRunOut(BaseModel):
    run_id: int
    status: str
    current_node: str | None = None
    last_seq: int = 0
    stream_url: str


# ----------------------------------------------------------------------- run


class RunStepOut(ORMBase):
    id: int
    run_id: int
    node_id: str
    agent_code: str
    status: str
    input_json: dict | None = None
    output_json: dict | None = None
    error_msg: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # 每次尝试的明细（一条一个尝试）。`status` / `error_msg` 只反映**最近一次**
    # 尝试；要复盘「第 1 次超时、第 2 次才成功」看这个数组。
    attempts_json: list[dict] = []


class RunOut(ORMBase):
    id: int
    conversation_id: int
    workflow_id: int
    status: str
    current_node: str | None = None
    last_seq: int = 0
    error_msg: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime | None = None


class RunDetailOut(RunOut):
    steps: list[RunStepOut] = []


class CancelOut(BaseModel):
    run_id: int
    status: str
    cancelled: bool


class ApprovalOut(ORMBase):
    """一条待审批项（V3.1）。

    审批人看到的就是这些：哪个节点要批、批什么、什么时候提出的。

    继承 ``ORMBase``（而不是直接 ``BaseModel``）是因为它要直接从 ``run_approval``
    的 ORM 实例上校验——少一个 ``from_attributes`` 就会在这一步炸掉。
    """

    id: int
    run_id: int
    node_id: str
    status: str
    prompt: str = ""
    comment: str | None = None
    decided_by: str | None = None
    required_approvals: int = 1
    approved_count: int = 0
    rejected_count: int = 0
    timeout_action: str = "reject"
    deadline_at: datetime | None = None
    requested_at: datetime | None = None
    decided_at: datetime | None = None


class ApprovalDecisionIn(BaseModel):
    """提交审批决策的请求体。"""

    approved: bool
    # 驳回时建议写清原因：它会进 run 的 error_msg，也是给下游模型的上下文
    comment: str = ""


class ApprovalDecisionOut(BaseModel):
    """提交决策后的回执。"""

    run_id: int
    approval_id: int
    approved: bool
    status: str
    comment: str | None = None
    decided_by: str | None = None
    pending: bool = False
    approved_count: int = 0
    required_approvals: int = 1


class ApprovalVoteOut(BaseModel):
    """会签中的一张审批票。"""

    id: int
    approval_id: int
    decided_by: str
    approved: bool
    comment: str | None = None
    created_at: datetime | None = None


class InteractOut(BaseModel):
    """当前待回答的交互提问（V4.33）。

    字段名用 snake_case 的对外口径（``allow_free_text`` / ``options``），与
    审批接口一致；ORM 上叫 ``options_json`` / ``allow_free_text``，由路由层
    手工映射，不做 ``model_validate``。
    """

    id: int
    run_id: int
    node_id: str
    status: str
    prompt: str = ""
    options: list[dict] = []
    allow_free_text: bool = True
    created_at: datetime | None = None


class InteractAnswerIn(BaseModel):
    """回答交互提问的请求体（V4.33）。

    ``value`` 命中某个选项的 value → 选项回答；否则按自由填写处理（只有节点
    允许自由输入时才接受）。``label`` 由服务端按选项定义回填，请求体里带的不作数。
    """

    value: str = ""
    label: str = ""


class InteractAnswerOut(BaseModel):
    """提交交互回答后的回执（V4.33）。"""

    run_id: int
    interaction_id: int
    node_id: str = ""
    value: str = ""
    label: str = ""
    free_text: bool = False
    answered_by: str | None = None
