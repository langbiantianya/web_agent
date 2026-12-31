# 核心编排与运行时

`app/core/` 包含主服务最关键的执行逻辑：LangGraph 工作流、模型调用、工具分发、事件广播、断线续传、审批暂停点、Redis 多实例协作和 Skill Runtime。

## 执行链路

```text
Orchestrator
  -> LangGraph StateGraph
  -> AgentRunner
  -> LLM / 工具分发
  -> RunHub（seq + 广播）
  -> EventWriter（批量落库）
  -> SSEWriter（实时 + 回放合并）
```

`POST /messages` 只负责创建 run；生成任务由后台协程执行，因此客户端断开不会终止生成。节点失败按指数退避重试，仍失败时写入 `error` 事件并结束 run。

## Workflow DAG

Workflow 的 `definition` 包含 `entry`、`nodes`、`edges` 和可选 `inputTemplate`。同一节点的多条无条件出边表示并行分叉，多条无条件入边表示等待全部上游完成后再汇聚。

```json
{
  "entry": "root",
  "nodes": [
    {"id": "root", "agentCode": "planner", "outputKey": "plan"},
    {"id": "left", "agentCode": "researcher", "outputKey": "left_out"},
    {"id": "right", "agentCode": "researcher", "outputKey": "right_out"},
    {"id": "join", "agentCode": "writer", "outputKey": "final"}
  ],
  "edges": [
    {"from": "root", "to": "left"},
    {"from": "root", "to": "right"},
    {"from": "left", "to": "join"},
    {"from": "right", "to": "join"}
  ],
  "inputTemplate": "问：{{user_input}}\n计划：{{plan}}\n左：{{left_out}}\n右：{{right_out}}"
}
```

条件边使用 `when` 表达式。表达式解析器不调用 `eval`，只支持比较、`and/or/not`、括号以及 `len/contains/lower/is_empty` 白名单函数；作用域是 `user_input`、`upstream.<outputKey>` 与 `visits.<节点id>`（该节点本次 run 已执行的次数，V4.34）。孤立节点、非法汇聚和越界模板变量在保存时就会被拒绝；环只放行受控回路——环上有回路控制节点（带 `rejectTarget` 的审批节点、或调度节点 `dispatcher`），或环上有 `when` 条件边（V4.34「循环到条件退出」）；次数上限是 `definition.maxLoops`（默认 3，超限抛 `LoopLimitExceeded`）。环路内部的回边不计入「汇聚入边」，所以循环头（入口边 + 回边）不会被误判。入度 ≥2 的节点用 `defer=True` 构图，汇聚节点等分支跑完只执行一次。

节点类型有五种：`agent`（默认）、`approval`（人工审批，可配 `rejectTarget` 把驳回意见打回指定节点）、`interact`（用户交互：给选项 + 可选自由填写，`run_user_input` 表 + `interact_required` / `interact_answered` 事件）、`dispatcher`（调度智能体：强制输出 `{"next": "<节点|END>"}`，出边即候选名单；V4.35 起调度指令里每个候选多带一句「它负责：…」，取自候选节点 `prompt` 的首个有效行，agent 型候选没写 prompt 时退到 Agent 的 `description`）与 `parallel`（并行节点 / 并行网关：多条无条件出边 = 并行分叉，多条入边 = 并行汇聚，不调模型，V4.34）。详见 V4.33、V4.34 与 V4.35。

## 审批与工具

- `type: "approval"` 的节点通过 LangGraph `interrupt()` 暂停。
- 暂停点由 `checkpoint.py` 保存；批准后从暂停节点继续，前面的节点不会重跑。
- 审批可配置会签人数、截止时间和 `reject/approve` 超时策略；投票按人唯一，计数在数据库
  中原子累加，后台巡检原子收口。
- `llm_endpoints.py` 每个节点从数据库按优先级加载启用的 OpenAI 兼容接口；
  `AgentRunner` 在尚未输出内容时自动切换到下一接口。
- 模型请求的内置工具、Skill 资源和 MCP 工具都先经过 `agent.tools` 白名单。
- `agent.tool_policy` 可进一步控制单个工具是否启用、同名工具并发和超时；禁用工具不会
  出现在模型工具清单中。
- 同名工具并发是**进程级**口径：闸门在 `tool_gates.py` 的进程级注册表里，按
  `tool_name` 索引，跨节点、跨并行分支共享同一个 `max_concurrency` 上限
  （不是每节点各一个——`AgentRunner` 是「一次节点执行」的生命周期）。工具超时时会取消
  本地任务并把取消传回远端（MCP 请求 / studio 调用），但远端是否真的停下不保证，所以
  回灌文案是「已放弃等待，远端可能仍在执行」。
- `skill_resource` 从数据库读取技能资源；`skill_exec` 通过 gRPC 调用独立 studio，主进程不执行技能脚本。
  `script` 是 SKILL.md 正文里写的相对技能根路径（如 `scripts/extract.py`，见 `skill_exec.py`），
  `scripts/`、`assets/` 资源作为 `ExecRequest.files` 交给 studio 在临时技能根目录还原（多文件 helper import 可用，V4.26）。
- `skill_pack.py` 按 Agent Skills 规范解析 SKILL.md（`normalize_skill_name` / `split_allowed_tools`，V4.27）；
  `skill_reader.format_skill_content` 把正文与资源清单包成 `<skill_content>`（V4.27）；`skill_context.py`
  的 progressive 模式注入 `<available_skills>` 目录。
- `run_code`（V4.23）让模型现场写代码（python / bash / node）交给同一个 studio 跑；与 `skill_exec` 同属可选工具，studio 不可用就不注册。
- MCP 支持 stdio 与 Streamable HTTP，工具名格式为 `mcp__<server>__<tool>`；同时支持
  resources、resource templates、prompts 和工具目录变更通知。
- MCP 连接失败会把服务器标成不可用（工具不展开），但标记带 TTL
  （`mcp_unavailable_ttl_sec`）：过期后重新按可用处理，空闲巡检还会定期重探；OAuth 的
  refresh token 被令牌端点明确拒绝时会清掉缓存并回落 `client_credentials`。
- 工具失败会作为 `tool_result` 回灌给模型，通常不会直接失败整个 run。
- 每次工具执行都会经 `tool_audit.py` 独立写入脱敏审计账本；审计失败只记日志，
  不改变工具结果。管理员通过 `/api/tool-audits` 按 run / 节点 / 工具 / 来源 / 结果过滤查询，
  结果默认保留 30 天。
- `trace.py` 校验并传播 W3C `traceparent`；每次工具调用创建 child span。

## Agent 运行时上下文（V4.13）

每个节点在组装 messages 时追加一条独立的 system 消息（`agent_context.py`）：
当前时间（含星期与时区）、知识截止提醒，以及**真的有可用工具**时的工具使用准则。
它排在技能正文之后、JSON 输出指令之前；`GET /api/agents/{code}/prompt-preview`
走同一个构造函数，预览与运行时逐字一致。

上下文超预算时 `_trim_to_budget()` 只裁历史、**不裁**开头任何一条 system 指令；
并且**当前输入（最后一条 user 消息）与最后一轮（本轮工具往返）无条件保留**，
其余历史从新到旧补到预算为止（V4.32：否则节点调过一次工具后 user 输入会被
工具往返挤掉）。
工具轮次预算的最后一轮用 `tool_choice="none"` 把工具收走，让模型基于已有结果作答
（端点不认该取值仍返回工具调用时，才以 `ToolLoopExceeded` 收口）。

## Agent 运行时组合、渐进技能与会话记忆（V4.15）

- `workflow_def.py` 的 `WorkflowNode.agentOverrides` 允许在节点上覆盖提示词、
  模型、温度、max tokens、工具、技能、技能模式与工具轮次；
- `agent_runtime.py` 用「浅拷贝 + 合并」应用覆盖，避免同一次 run 的多个节点
  互相串配置；它也是 `AgentRunner`、运行时上下文与提示词预览计算实际工具表的
  唯一口径；
- `skill_context.py` 支持 `eager`（整篇注入）与 `progressive`（只注入目录）；
  progressive 下模型通过内置 `skill_read` 按需读正文，白名单仍走
  `current_skill_codes` contextvar；
- `context_compaction.py` 在历史超阈值时用工作流首个 Agent 的 LLM 连接生成
  滚动摘要，写回 `conversation.context_summary` / `context_summary_upto_id`，
  后续只装「摘要 + 水位后的原文」；摘要调用不向用户事件流发事件，失败则退回
  原文裁剪；
- 未配置工具的 Agent 在执行侧得到空白名单（而不是「不限制」），避免提示词注入
  诱使模型调用未授权工具。

设计细节：[V4.15](../design/v4.15-agent-runtime-composition.md)。

## JSON Schema 校验与上游结构化输出（V4.17）

- `agent_response_format.py` 在解析 JSON 后按 `response_schema` 做实例校验；
  不合 Schema 抛 `ResponseFormatError(schema_error=True)`，共用节点重试预算；
- Schema 本身在 Agent 写入、`agent_overrides` 写入和纯表单解析时校验，
  远程 `$ref` 直接拒绝，错误码统一为 `invalid_response_schema`；
- `run_graph.py` 的 `RunState.upstream_json` 保存 JSON 节点的解析值，原有
  `upstream` 文本保持不变；下游模板可用
  `{{upstream.<outputKey>.<field>}}`（支持嵌套对象与数组下标）取值；
- 保存期只校验 outputKey；字段不存在或上游不是 JSON 时保留原占位符。

设计细节：[V4.17](../design/v4.17-json-schema-and-upstream-fields.md)。

## 事件与多实例

每条事件由 `RunHub` 分配单调递增的 `seq`。`EventWriter` 按 20 条或 50ms 批量写入 `run_event`，避免每个 token 单独写数据库。

开启 Redis 后：

- Pub/Sub 负责跨实例实时广播。
- Redis Stream 负责事件回放。
- 归属租约记录 run 由哪个实例执行并持续续期。
- 控制频道传播取消信号。
- 新实例启动只回收无主 run，不误杀其他实例仍在执行的任务。

没有 Redis 时使用进程内总线和数据库回放，适合单实例开发。

## 敏感内容前置过滤

`sensitive.py` 在调用 LLM 前执行字符 n-gram 与逻辑回归分类。命中后返回 `422`，不创建 run，也不调用模型。工具输出回灌前也会经过同一过滤边界：所有工具的返回文本（含失败说明）统一在 `execute_tool` 的出口过滤一次，判定在线程池里跑，不阻塞事件循环。

## 源码索引

| 文件 | 职责 |
| --- | --- |
| `orchestrator.py` | run 生命周期、节点调度、审批恢复 |
| `run_graph.py` | LangGraph 图构建、节点执行和审批节点 |
| `agent_runner.py` | OpenAI 兼容流式调用与工具闭环 |
| `agent_context.py` | 运行时上下文：当前时间、知识截止提醒、工具使用准则（编排器与提示词预览共用） |
| `agent_runtime.py` | Agent 有效工具表/轮次预算、工作流节点级 `agentOverrides` 合并 |
| `context_compaction.py` | 长会话滚动摘要：触发阈值、保留窗口、摘要调用与水位持久化 |
| `json_shape.py` | 请求 Schema 与工作流覆盖共用的 JSON 深度/规模守卫 |
| `workflow_templates.py` | 常用 Agent 工作流模板注册与图定义展开（V4.16 起，V4.36 共 13 个） |
| `tool_policy.py` | 工具启用、并发和超时策略 |
| `tool_gates.py` | 按 `tool_name` 索引的进程级工具并发闸门 |
| `llm_endpoints.py` | 数据库 LLM 接口优先级与兼容回退 |
| `tools.py` | 内置工具注册表和动态工具分发 |
| `tool_audit.py` | 工具参数/结果脱敏、审计落库与保留期清理 |
| `run_hub.py` | seq 分配、广播和取消 |
| `event_writer.py` | 事件批量落库 |
| `event_log.py` | 数据库与 Redis Stream 回放抽象 |
| `sse_writer.py` | 实时事件和回放合并去重 |
| `bus.py` | 进程内与 Redis Pub/Sub 总线 |
| `lease.py` | Redis 归属租约与控制频道 |
| `checkpoint.py` | SQLite / Redis 审批暂停点 |
| `approval_timeout.py` | 会签超时巡检与原子收口 |
| `admin_auth.py` / `admin_authz.py` | 客户端与 admin-web 共用后台 Session 解析、Casbin 授权和 CSRF 摘要校验 |
| `trace.py` | W3C traceparent 校验、生成与上下文传播 |
| `skill_*.py` | Skill 解析、导入、提示词注入和资源读取；`skill_import.py` 归一标准 Agent Skills 目录包（`<name>/SKILL.md` + 可选 `scripts/` `references/` `assets/`，V4.25）并做 zip 防护 |
| `mcp/` | MCP 传输、连接管理和命名映射 |
| `studio.py`、`skill_exec.py`、`code_exec.py` | studio gRPC 客户端、技能脚本校验与通用代码执行（V4.23） |

## 相关文档

- [API 与 SSE 协议](../api/README.md)
- [版本化主设计目录](../design/README.md)
- [studio 执行服务](../../services/studio/README.md)
