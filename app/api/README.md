# API 与事件协议

`app/api/` 暴露 REST API、SSE 事件流、用户 OIDC 登录和短期 ticket 鉴权。
路由实现位于 `routes/`，`deps.py` 提供数据库会话、用户服务端会话、CSRF 与续传位置解析。

## 两个域，两个服务（V4.11）

路由表分成两个：

| 路由表 | 内容 | 挂在哪 |
| --- | --- | --- |
| `client_router` | 登录、会话目录、会话历史、运行、自检、工具目录 | **客户端容器** |
| `admin_router` | Agent / Workflow / LLM / MCP / Skill / 工具审计 / 登录供应商 | **管理容器**（admin-web） |

管理面路由整体从客户端服务迁到 admin-web，**路径不变**（`/api/agents` 等），
代码在 `services/admin_web/legacy/`，由 `services/admin_web/api_app.py` 提供
——数据库会话换成管理账号的。目的是让客户端服务彻底不读后台身份与授权表，
客户端数据库账号才能收回管理域表的权限（见
[V4.11 权限域分离](../design/v4.11-account-separation.md)）。

拆分是**结构性**的：客户端进程 import `app.main` 时不会拉进任何后台鉴权模块
（`app.api.deps` 只留用户侧依赖，管理面依赖在 `app.api.admin_deps`）。

下面两张表按域分开列。

## 客户端侧接口（客户端容器）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/agents` | 列出或创建 Agent |
| GET/PUT/DELETE | `/api/agents/{code}` | Agent 详情、更新或删除 |
| GET | `/api/agents/{code}/prompt-preview` | 预览 Skill、运行时上下文与 JSON 输出约束注入后的提示词 |
| GET | `/api/tools` | 当前部署可用的工具目录 |
| GET | `/api/tool-audits` | 管理员分页查询工具审计摘要 |
| GET | `/api/tool-audits/{id}` | 管理员查看脱敏参数与限长结果 |
| ANY | `/api/admin-users/**` | 退役入口，统一返回 `410 Gone` |
| GET | `/api/catalog` | 普通用户可读的 Workflow/Agent 公开摘要 |
| GET/POST | `/api/workflows` | 列出或创建 Workflow |
| GET/PUT/DELETE | `/api/workflows/{code}` | Workflow 详情、更新或删除 |
| GET/POST | `/api/conversations` | 列出或创建会话 |
| GET | `/api/conversations/{id}/messages` | 获取会话消息历史 |
| GET | `/api/conversations/{id}/active-run` | 获取进行中的 run，没有则返回 `null` |
| POST | `/api/conversations/{id}/messages` | 发送消息并立即返回 `runId` |
| GET | `/api/runs/{id}` | run 详情和节点执行记录 |
| GET | `/api/runs/{id}/messages` | run 的最终消息 |
| POST | `/api/runs/{id}/cancel` | 取消生成 |
| GET/POST | `/api/runs/{id}/approval` | 查询或提交人工审批/会签投票 |
| GET | `/api/runs/{id}/stream` | 订阅 SSE 事件流 |
| POST | `/api/auth/sse-ticket` | 获取短期 SSE ticket |
| GET | `/api/auth/providers` | 列出公开登录供应商（含 V4.31 的 `kind=mock` 合成项） |
| POST | `/api/auth/oauth/{provider}/start` | 发起 OIDC + PKCE 登录 |
| GET | `/api/auth/oauth/{provider}/callback` | OIDC 回调 |
| POST | `/api/auth/mock/login` | 模拟 SSO 登录（V4.31，仅 `MOCK_SSO_ENABLED=true` 时存在，否则 404） |
| GET | `/api/auth/me` | 当前用户资料 |
| POST | `/api/auth/logout` / `logout-all` | 撤销当前/全部会话 |
| GET/POST/PUT/DELETE | `/api/oauth-providers` | 管理员维护登录供应商 |
| GET | `/api/health` | 健康检查 |
| GET/POST | `/api/llm-endpoints` | 列出或新增数据库 LLM 接口配置 |
| GET/PUT/DELETE | `/api/llm-endpoints/{code}` | 查询、更新或删除接口配置 |

普通用户使用 `/api/catalog`，该接口只返回 Workflow/Agent 公开摘要，不返回
提示词或凭据。

`POST /api/conversations` 的入口**二选一**（V4.14）：`{"workflow_code": "..."}`
直接按工作流开会话；`{"agent_code": "..."}` 按智能体开会话——解析该智能体绑定的
编排工作流（`agent.workflow_code`）并把会话绑到它上面。两个都给或都不给是
400 `bad_request`；智能体未绑定编排、已停用或绑定的工作流不可用时是 409。
`/api/catalog` 的 `agents` 每项带 `workflow_code`（空串 = 不能作为入口）。
目录支持可选分页参数 `limit`（1–500，默认 500）与 `offset`（默认 0），响应新增
`pagination` 字段（`limit` / `offset` / `total_workflows` / `total_agents` /
`has_more_workflows` / `has_more_agents`）；超过 500 条时用 `offset` 翻页，
不再静默截断。

## 管理面接口（管理容器）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/agents` | 列出或创建 Agent |
| GET/PUT/DELETE | `/api/agents/{code}` | Agent 详情、更新或删除 |
| GET | `/api/agents/{code}/prompt-preview` | 预览 Skill、运行时上下文与 JSON 输出约束注入后的提示词 |
| GET/POST | `/api/workflows` | 列出或创建 Workflow |
| GET/PUT/DELETE | `/api/workflows/{code}` | Workflow 详情、更新或删除 |
| GET/POST | `/api/llm-endpoints` | 列出或新增数据库 LLM 接口配置 |
| GET/PUT/DELETE | `/api/llm-endpoints/{code}` | 查询、更新或删除接口配置 |
| ANY | `/api/skills/**` | 技能草稿、发布、归档、回滚与导入 |
| ANY | `/api/mcp/servers/**` | MCP 服务器、工具目录与刷新 |
| GET | `/api/tool-audits` | 管理员分页查询工具审计摘要 |
| GET | `/api/tool-audits/{id}` | 管理员查看脱敏参数与限长结果 |
| ANY | `/api/oauth-providers/**` | 退役入口，统一返回 `410 Gone`（改用 `/admin/api/oauth-providers`） |
| ANY | `/api/admin-users/**` | 退役入口，统一返回 `410 Gone` |

Skill 与 MCP 管理接口分别位于 `/api/skills` 和 `/api/mcp/servers`。这些管理
读/写接口只接受独立 admin-web 签发的后台 Session Cookie，并按
`workflow|agent|skill|mcp|llm|audit`.object/action 调用 Casbin。

后台 API 写请求同时校验 Origin、后台 CSRF Cookie、Session 中的 CSRF 摘要和 Casbin
权限。同一浏览器还存在普通用户 Session 时，后台调用使用
`X-Admin-CSRF-Token`；后台 Session 单独使用时也可继续使用 `X-CSRF-Token`。

客户端和管理端 OAuth Provider 的日常维护入口是独立后台
`/admin/oauth-providers`。`/api/auth/providers` 只返回
`client_login_enabled=1` 的公开项；管理端登录入口只使用
`admin_login_enabled=1` 的 Provider。

V4.31 起还有一条**仅测试 / 演示环境**的模拟 SSO 入口：`MOCK_SSO_ENABLED=true`
时 `/api/auth/providers` 多出一个 `kind="mock"` 的合成项（不在 `oauth_provider`
表里），`POST /api/auth/mock/login` 用固定账号口令（`MOCK_SSO_USERNAME` /
`MOCK_SSO_PASSWORD`，默认 `user01` / `666666`）直接建立本地用户与服务端会话。
默认关闭、生产不要打开；设计见 [V4.31](../design/v4.31-mock-sso.md)。

Skill 生命周期接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/skills/{code}/publish` | 发布草稿 |
| POST | `/api/skills/{code}/restore` | 恢复归档技能为草稿 |
| POST | `/api/skills/{code}/rollback` | 回滚正文与全部资源到指定修订 |

MCP 除工具目录外还提供 resources、resource templates 与 prompts 的实时查询。在线状态明确
标记为实例级，不代表跨实例共识。

LLM 接口配置要求 `llm.read`/`llm.write`，API Key 不回显。多个启用项按 `priority` 数值
从小到大尝试；同一优先级按创建顺序稳定排序。请求尚未输出内容时失败会切换下一项，
已经向客户端输出 token 或 reasoning 后不会重放另一接口。

## 用户登录与请求约定

浏览器登录后只持有两个 Cookie：

- `__Host-wa_session`：HttpOnly、Secure、SameSite=Lax；
- `__Host-wa_csrf`：Secure、SameSite=Strict，前端读取后放入 `X-CSRF-Token`。

本地 HTTP 开发可设 `USER_SESSION_COOKIE_SECURE=false`，Cookie 名会去掉
`__Host-` 前缀。所有 `POST/PUT/PATCH/DELETE` 都校验 CSRF；生产 OIDC 回调还必须
配置固定 `OAUTH_PUBLIC_BASE_URL`。OAuth access token 不进入浏览器存储。

## 创建会话并订阅

下面的 `COOKIE`、`CSRF` 是已登录浏览器会话的两个 Cookie 值：

```bash
BASE=http://127.0.0.1:8000

CONV=$(curl -s -X POST "$BASE/api/conversations" \
  -H "Cookie: wa_session=$COOKIE; wa_csrf=$CSRF" \
  -H "X-CSRF-Token: $CSRF" \
  -H 'Content-Type: application/json' \
  -d '{"workflow_code":"default_pipeline"}' | jq -r .id)

RUN=$(curl -s -X POST "$BASE/api/conversations/$CONV/messages" \
  -H "Cookie: wa_session=$COOKIE; wa_csrf=$CSRF" \
  -H "X-CSRF-Token: $CSRF" \
  -H 'Content-Type: application/json' \
  -d '{"content":"帮我规划一次技术分享"}' | jq -r .run_id)

TICKET=$(curl -s -X POST "$BASE/api/auth/sse-ticket" \
  -H "Cookie: wa_session=$COOKIE; wa_csrf=$CSRF" \
  -H "X-CSRF-Token: $CSRF" \
  -H 'Content-Type: application/json' -d "{\"run_id\":$RUN}" | jq -r .ticket)

curl -N -H "Cookie: wa_session=$COOKIE" \
  "$BASE/api/runs/$RUN/stream?ticket=$TICKET&last_seq=0"
```

创建消息的响应是 `202`，生成在后台继续执行。SSE ticket 有效期为 60 秒，
绑定 `user + run`；每次重连都应重新签发。用户、消息、run、审批和流都按
服务端会话身份查询，客户端不能提交 `user_id`。

单条 SSE 连接最多存活一个 ticket TTL。到期时服务端发送不占 `seq` 的
`ticket_expired` 控制事件，客户端换票重连；新连接会重新校验 session，因此登出和
用户停用最多在一个 TTL 内切断已有流。

## 事件类型

| 事件 | 含义 | 占用 seq |
| --- | --- | --- |
| `node_start` | 节点开始 | 是 |
| `token` | 文本增量 | 是 |
| `reasoning` | 思维链增量 | 是 |
| `tool_call` | 模型请求调用工具 | 是 |
| `tool_result` | 工具执行结果 | 是 |
| `node_end` | 节点结束 | 是 |
| `approval_required` | 流程停在审批节点 | 是 |
| `approval_vote` | 一张会签票被接受 | 是 |
| `approval_timeout` | 审批按截止时间策略收口 | 是 |
| `approved` / `rejected` | 审批结果（`rejected` 带 `rejectTarget` 时 run 不终止，而是被打回该节点） | 是 |
| `interact_required` | 流程停在用户交互节点（V4.33，带 `prompt` / `options` / `allowFreeText`） | 是 |
| `interact_answered` | 用户回答了交互提问（V4.33，带 `value` / `label` / `freeText` / `answeredBy`） | 是 |
| `error` | run 出错 | 是 |
| `done` | run 正常结束 | 是 |
| `: ping` | SSE 注释行心跳 | 否 |

`id:` 字段就是 `seq`。客户端重连时传 `last_seq` 或 `Last-Event-ID`，服务端会从下一条事件继续发送。只有 `done` 是终止事件；审批挂起时连接保持打开。

请求可携带 W3C `traceparent`。服务会校验格式、生成必要子上下文，并在响应头返回当前
`traceparent`；该上下文继续传给工具、studio、dispatcher 和 sandbox。

## 恢复与错误

| 场景 | 行为 |
| --- | --- |
| 页面刷新 | 拉消息历史，再查 `active-run`，从 `last_seq=0` 回放 |
| 网络中断 | 使用 `Last-Event-ID` 或本地 `last_seq` 续传 |
| run 已结束 | 回放剩余事件；事件已归档时合成 `done` |
| 事件已清理 | 返回 `410` 和最终消息地址 |
| 服务重启 | 启动恢复扫描遗留 `running` run，并按租约判断是否可回收 |

常见错误码：`400` 参数错误、`401` 未登录或 ticket 无效、`403` Origin/CSRF
校验失败、`404` 资源不存在或越权、`409` 并发或审批冲突、`410` 事件不可回放、
`422` 敏感内容被前置过滤。

## 相关文档

- [主服务入门](../README.md)
- [核心编排与数据流](../core/README.md)
- [V1 API 设计](../design/v1-foundation.md#8-api-设计)
