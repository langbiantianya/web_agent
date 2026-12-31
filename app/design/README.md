# web_agent 主服务设计索引

主设计按版本拆分。当前已实现系统由 V1–V4.17 累积组成；V4.6 的用户 OIDC
登录、服务端会话与历史归属已落地并通过真 PostgreSQL 验证。V4.7 已实现
独立 admin-web 服务、OAuth 管理员、账号密码超级管理员、Casbin RBAC 与业务
管理页，并退役旧管理员 API Key 栈（其 Ludic 渲染层已在 V4.10 收尾时迁出）。
V4.8 已把 workflow 配置从手写 JSON 替换为拖拽画布编排器。V4.9 已给 Agent
增加「输出格式」配置：可选 JSON 输出并附 JSON Schema，服务端负责校验模型
确实返回了 JSON。V4.10 已完成后台前端到 SvelteKit 的迁移（A–E + 收尾）：
登录页、业务页、错误页与工作流画布全部由 `services/admin_ui` 渲染，
**Python 不再渲染任何前端页面**；客户端验证台也迁到 `services/client_ui`。
V4.11 把客户端账号与管理账号的权限域分开。V4.12 把 admin-ui 改为纯静态站点
（SvelteKit SSG）：静态产物打进 admin-web 镜像、在 `/admin` 下同源分发，浏览器
直接调 `/admin/api/*`，校验全部回到 Python。V4.13 给 Agent 加了运行时上下文
（当前时间、知识截止提醒、有工具时的使用准则），上下文裁剪不再丢 system 指令，
工具轮次最后一轮用 `tool_choice="none"` 强制收尾。V4.14 把智能体从「一条提示词」
变成「指令 + 能力 + 编排」（`agent.workflow_code` 绑定编排工作流，会话可以按
`agent_code` 进入），并把页面权限配置从逐页矩阵换成「导航分组 → 页面 → 权限」
三层权限树。V4.15 又把 Agent 做成可组合运行时配置：工作流节点级覆盖、技能
渐进披露（`skill_read`）与会话滚动摘要；V4.16 给新建工作流增加了常用
Agent 流模板；V4.17 补上 JSON Schema 服务端实例校验与上游 JSON 字段寻址；
仍未完成的事项（真实 IdP 联调等）
以 [TODO](../../docs/design/TODO.md) 为准。
版本页不重复粘贴早期章节，因此排障或修改基础协议时要回到对应版本。

| 版本 | 文档 | 主要内容 |
| --- | --- | --- |
| V1 | [单实例基础版](v1-foundation.md) | 目标、架构、持久化、SSE、线性流水线 |
| V2 | [多实例与 LangGraph](v2-multi-instance.md) | Redis、租约、Stream 回放、LangGraph |
| V3 | [编排、审批、工具与安全](v3-orchestration.md) | DAG、审批、工具、PG、敏感过滤 |
| V4 | [MCP、Skill 与脚本执行](v4-tools-skills.md) | MCP、Skill、studio 调用侧 |
| V4.1 | [数据库 LLM 接口与故障切换](v4.1-llm-endpoints.md) | 多接口优先级、加密 Key、请求失败自动切换 |
| V4.2 | [后台治理与运行期维护](v4.2-admin-maintenance.md) | Skill 后台、MCP 空闲回收、checkpoint 孤儿清理、测试隔离 |
| V4.3 | [工具审计与结果持久化](v4.3-tool-audit.md) | 独立审计账本、脱敏参数与结果、管理员查询、保留期清理 |
| V4.4 | [治理、审批与运行时收口](v4.4-governance-runtime.md) | 管理员与角色、Skill 生命周期、会签超时、工具策略、MCP 资源、Trace、取消、配额与指标 |
| V4.5 | [备份恢复、沙箱准入与成本闭环](v4.5-recovery-governance.md) | PostgreSQL PITR、自定义 seccomp、共享配额、真实资源成本、MCP OAuth |
| V4.6 | [用户 OAuth 登录与会话历史归属](v4.6-user-oauth-conversation.md) | OIDC 登录、本地用户、服务端会话、会话 owner 隔离与迁移方案 |
| V4.7 | [独立 admin-web、Casbin RBAC 与 Ludic SSR](v4.7-oauth-admin.md) | 独立容器、OAuth `admin_user`、账号密码超级管理员、Casbin、页面/组件权限、三主题、六类业务页与旧管理栈退役 |
| V4.8 | [Workflow 可视化编排器](v4.8-workflow-visual-editor.md) | 拖拽画布编排、节点 `label`、definition 顶层 `layout` 坐标、服务端校验端点与结构化问题定位、撤销重做与自动布局 |
| V4.9 | [Agent JSON 响应值配置](v4.9-agent-json-response.md) | 输出格式（text/json）、JSON Schema、提示词层约束与服务端解析校验 |
| V4.10 | [后台前端迁移到 SvelteKit](v4.10-sveltekit-admin-ui.md) | SvelteKit 3 + Svelte 5 runes + Tailwind 4、Python 侧管理面 JSON API、鉴权转发契约、i18n 词典、A–E 迁移阶段 |
| V4.11 | [客户端账号与管理账号的权限域分离](v4.11-account-separation.md) | 路由分域（客户端/管理面）、管理面路由迁到 admin-web、按表的权限域分离与默认权限收回 |
| V4.12 | [admin-ui 改为 SSG，由 admin-web 同源托管](v4.12-admin-ui-ssg.md) | `adapter-static` 预渲染、`200.html` 回退、`routes/admin_ui.py` 静态分发、浏览器直连 `/admin/api/*`、校验归后端 |
| V4.13 | [Agent 运行时上下文与工具闭环收尾](v4.13-agent-runtime-context.md) | 节点执行时注入当前时间 / 知识截止提醒 / 工具使用准则、system 指令不被裁剪、最后一轮 `tool_choice="none"` 强制收尾 |
| V4.14 | [智能体工作流化与页面权限树](v4.14-agent-workflow-and-permission-tree.md) | `agent.workflow_code` 绑定编排、`agent_code` 会话入口、被绑定的工作流不可删/停用；页面权限改为「导航分组 → 页面 → 权限」三层树与整树保存 |
| V4.15 | [Agent 运行时组合、渐进技能与长会话记忆](v4.15-agent-runtime-composition.md) | 节点级 `agentOverrides`、技能渐进披露与 `skill_read`、会话滚动摘要、Agent 模型参数/轮次预算补齐暴露 |
| V4.16 | [常用 Agent 工作流模板](v4.16-agent-workflow-templates.md) | 新建工作流可选单步对话、计划执行总结、初稿优化、并行评审、人工审批等常用骨架 |
| V4.17 | [JSON Schema 校验与上游结构化输出](v4.17-json-schema-and-upstream-fields.md) | 输出不合 Schema 触发节点重试；`upstream_json` 状态与 `{{upstream.<outputKey>.<field>}}` 模板寻址 |
| V4.23 | [studio 代码执行工具与工具配置页 studio 分组](v4.23-studio-code-tools.md) | `run_code`（模型现场写的代码交给 studio fast 档）、管理端探活 studio、工具目录 `source=studio` 与可用性 |
| V4.24 | 单租户收敛——无独立设计页，见 [设计总目录发布说明](../../docs/design/README.md#发布说明单租户收敛v424) | 删除多租户（表列/索引、Casbin 域、`?tenantId=`、`X-Tenant-ID`），`0031_drop_tenant` 不可逆 + `scripts/tenant_preflight.py` 预检；相关页面（V4.7/V4.11/V4.14 等）已按新口径改写 |
| V4.25 | [标准技能包（zip）导入与技能配置流程](v4.25-skill-package-import.md) | Agent Skills 目录包归一、zip 预览 / 导入 / 覆盖导入、技能资源上传删除、表单补齐 license / compatibility / 运行档 |
| V4.26 | [Skill CLI 执行（复用 studio）](v4.26-skill-cli.md) | 按 SKILL.md 正文里的相对路径执行 `scripts/` 下的脚本、`ExecRequest.files` 多文件运行包（helper / assets）、shebang 推断与 fast / isolated 双档还原（V4.27 移除了自创的 `metadata.cli-entry`） |
| V4.27 | [Agent Skills 规范一致性](v4.27-agent-skills-spec.md) | 对齐 agentskills.io 规范与 `skills-ref validate`：frontmatter 字段全集与约束、Unicode name + NFKC、`allowed-tools` 空格分隔、资源路径放开 Unicode、导出标准目录包、`<available_skills>` 目录与 `<skill_content>` 激活结果、删除 `metadata.cli-entry` |
| V4.29 | [短篇小说多智能体工作流](v4.29-short-story-workflow.md) | 模板 `short_story`（设定 → 人工确认 → 写作 → 审校 → 排版）、安装脚本装入四智能体实例 `short_story`、标准排版技能 `short-story-typesetter`（`scripts/format_markdown.py` 输出 Markdown 文件） |
| V4.30 | [工具停用开关对客户端只读](v4.30-tool-setting-client-readonly.md) | `tool_setting` 从管理域挪到客户端域并列入 `CLIENT_READONLY_TABLES`：运行期「停用工具」兜底（`_disabled_tool_names`）用客户端账号读得到，写只走管理端 |
| V4.31 | [模拟 SSO 与未登录首屏修正](v4.31-mock-sso.md) | 测试 / 演示环境用固定账号（`user01` / `666666`）的模拟 SSO 登录：`MOCK_SSO_ENABLED=true` 时 `/api/auth/providers` 多出 `kind=mock`、`POST /api/auth/mock/login` 直接建服务端会话；未登录首屏不再误报「后端不可用」 |
| V4.32 | [上下文裁剪不再挤掉当前输入](v4.32-trim-keeps-current-input.md) | `_trim_to_budget` 在工具轮次之后把 user 输入（节点输入，含上游正文）裁掉：短篇小说排版节点第 2 轮看不到 `## final_story`；修复为「当前输入与最近一轮无条件保留，其余从新到旧补到预算」 |
| V4.33 | [工作流编排三件新能力：用户交互节点、审批驳回打回、调度智能体](v4.33-interact-dispatch-reject-loop.md) | 节点类型 `interact`（选项 + 自由填写，`run_user_input` + 两个新事件）与 `dispatcher`（模型输出 `{"next": …}` 选下一站或 END）；`approval.rejectTarget` 把驳回意见打回指定节点；受控的环 + `maxLoops` 次数上限；短篇小说模板驳回打回设定节点 |
| V4.34 | [并行节点与循环到条件退出](v4.34-parallel-node-and-conditional-loop.md) | 节点类型 `parallel`（分叉 / 汇聚网关，不调模型）；入度 ≥2 的节点 `defer=True`，汇聚只执行一次（修分支不等长时 join 跑两次）；条件环（环上有 `when` 边）放行、回边不算汇聚入边；`when` 作用域加 `visits.<节点id>`；`parallel_review` 改显式并行节点 + 新模板 `loop_until_pass` |
| V4.35 | [调度节点的「候选下一步」：在下游多个节点里选一个](v4.35-dispatcher-candidate-picker.md) | 调度节点检查器新增「候选下一步」区块：一行一个候选（带移除）+ 下拉框把别的节点加成候选（加 / 移 = 加 / 删无条件出边），画布副标题报候选数；调度指令里每个候选多带一句「它负责：…」（候选节点 prompt 首行；agent 型候选没写 prompt 时退到 Agent 的 description；截断 60 字） |
| V4.36 | [又一批常用工作流模板](v4.36-more-workflow-templates.md) | 再加 5 个模板（共 13 个）：`parallel_debate`（正反方辩论 → 裁判汇总）、`translate_review`（翻译 → 校对 → 定稿）、`meeting_minutes`（要点 → 待办 → 成稿）、`approval_rework`（审批驳回打回重做）、`triage_dispatch`（调度三选一分拣）；只加模板数据与测试，无新节点类型 / 无迁移 |
| V4.37 | [短篇小说流程优化：审校报告 + 写作/审校条件环 + 定稿清理](v4.37-short-story-review-loop.md) | `short_story` 模板与安装脚本升级：审校只输出「结论：通过 / 不通过」+ 修改意见，不通过且 `visits.review < 3` 时打回 `write` 重写；通过或到 3 轮上限进入 `finalize` 产出干净 `final_story` → `format`；四智能体实例不变（`finalize` 复用审校 Agent + 节点级 prompt 覆盖）；无运行时改动 / 无迁移 |
| V4.38 | [client-ui 改为 SSG + 独立测试用 SSO IdP](v4.38-client-ui-ssg-and-sso-idp.md) | client-ui 改 `adapter-static` 预渲染（根路径、`paths.relative=false`、`200.html` 回退、CSP meta），由客户端服务 `app/api/routes/client_ui.py` 同源分发，删掉 Node 网关与 `client-ui` 容器（web-client 直接占宿主 8000）；新增独立 `services/sso_idp`（OIDC authorization code + PKCE S256 + RS256/JWKS，固定账户 `user01` / `admin`，口令均为 `666666`），compose 端口 8007，脚本幂等写入 provider 与 `groups=admin → admin` 映射 | 已完成 |
| V4.39 | [admin「外观偏好」改为下拉即保存](v4.39-preferences-autosave.md) | 外观偏好页删掉「保存变更」按钮：三个 `<select>` 一改就立即预览（写 `<html>` 的 dataset）并自动 `PUT /admin/api/preferences`；同一时刻只发一个请求、在途改动合并到下一轮再存最新值，成功清空队列后才弹一次 `toast.saved`，失败回滚到最近一次落库的取值；移除页面草稿追踪（不再有未保存草稿），新增 `preferences.saving` 文案；后端校验 / 审计 / 权限不变，无迁移 | 已完成 |
| V4.40 | [管理端外壳独立滚动（侧栏 / 内容各自滚）](v4.40-independent-shell-scroll.md) | 根布局非登录分支的外壳从 `min-h-screen` 改成 `h-screen overflow-hidden`，右侧列加 `min-h-0`，内容 `<main>` 加 `min-h-0 flex-1 overflow-y-auto overscroll-contain`——内容区是唯一纵向滚动容器、顶栏（在 `<main>` 外）常驻；`Sidebar` 的 `<aside>` 加 `overflow-y-auto overscroll-contain`，菜单超高时自己滚。纯 Tailwind 工具类改动，无后端 / 无迁移 | 已完成 |
| V4.41 | [内置 admin 角色补上 casbin.role_read / casbin.role_manage](v4.41-admin-role-casbin-permissions.md) | SSO 登录的 `admin`（内置 `role:admin`）进得去「权限管理」却保存不了：写端点要组件 `permission_tree` 的 `casbin.role_manage`，而默认策略没给。`DEFAULT_POLICIES` 补 `casbin.role_read` + `casbin.role_manage`；迁移 0033 给存量库按需补写并 bump `authz_policy_version`；`role:admin` 的必须保留集合也加上 `casbin.role_manage`（防自锁） | 已完成 |

跨项目版本历史、已移除方案和任务导航见 [设计总目录](../../docs/design/README.md)。未完成事项只在 [TODO](../../docs/design/TODO.md) 中维护。

## 阅读建议

- 第一次了解系统：先读 [app/README.md](../README.md)，再读 V1 和 V4。
- 排查 run/SSE：读 V1、V2 与 V3。
- 修改 Workflow：读 V1、V2-b、V3。
- 接入 MCP 或 Skill：读 V3.2、V4。
- 配置模型地址、Key 或故障切换：读 V4.1。
- 管理 Skill、排查运行期资源残留：读 V4.2。
- 排查工具参数、结果、耗时或敏感输出：读 V4.3。
- 管理用户、管理员角色、Skill 发布、审批会签或 sandbox 生命周期：读 V4.4。
- 配置数据库恢复、自定义 seccomp、跨 studio 配额、成本费率或 MCP OAuth：读 V4.5。
- 设计或实现终端用户登录、Cookie 会话和用户历史隔离：读 V4.6。
- 设计或实现独立 admin-web 容器、平台超级管理员、Casbin、Ludic SSR、UI 权限和主题：读 V4.7。
- 设计或实现工作流的拖拽画布编排、节点属性、条件边和实时校验：读 V4.8。
- 设计或实现 Agent 的 JSON 输出契约、JSON Schema 与输出解析：读 V4.9。
- 设计或实现后台前端的 SvelteKit 迁移、管理面 JSON API 与鉴权转发契约：读 V4.10。
- 排查客户端账号与管理账号的权限边界、管理面路由挂载位置：读 V4.11。
- 修改 admin-ui 的 SSG 构建、静态分发规则或「校验在前端还是后端」：读 V4.12。
- 修改 Agent 的提示词装配、上下文裁剪或工具轮次预算：读 V4.13。
- 修改智能体的编排绑定、`agent_code` 会话入口，或后台页面权限树：读 V4.14。
- 修改节点级 Agent 覆盖、技能渐进披露（`skill_read`）与会话滚动摘要：读 V4.15。
- 增加或修改 Agent 流模板：读 V4.16。
- 修改 JSON Schema 校验策略、上游 JSON 字段寻址或失败重试语义：读 V4.17。
- 修改 studio 代码执行工具（`run_code` / `skill_exec`）或工具配置页的 studio 分组：读 V4.23。
- 上传 / 导入标准 Skill 包（zip）、改技能配置流程或技能资源：读 V4.25。
- 执行技能里的 CLI（多文件 helper / assets / shebang 入口）：读 V4.26。
- 核对 Agent Skills 规范一致性（frontmatter 校验、name、allowed-tools、目录包导出、激活结果）：读 V4.27。
- 新增或修改短篇小说工作流、审批确认闸门与排版技能：读 V4.29；流程里的审校回环 / 定稿清理读 V4.37。
- 排查工具停用开关的权限、或 `tool_setting` 为什么客户端只读：读 V4.30。
- 配置客户端「模拟 SSO」登录（固定账号 `user01` / `666666`），或排查未登录首屏报「后端不可用」：读 V4.31。
- 排查「上游输入里明明有、模型却说没有」的上下文裁剪问题，或修改 `_trim_to_budget`：读 V4.32。
- 新增 / 修改用户交互节点（interact）、审批驳回打回（rejectTarget）、调度智能体（dispatcher）或环回上限 maxLoops：读 V4.33。
- 新增 / 修改并行节点（parallel）、汇聚只跑一次（defer）、条件环或 `visits.<节点id>` 循环计数：读 V4.34。
- 配置调度节点（dispatcher）的「候选下一步」、或调整调度指令里给模型看的候选说明：读 V4.35。
- 挑选 / 新增内置工作流模板（辩论、翻译校对、会议纪要、审批打回、工单分拣）：读 V4.36（上一批见 V4.16、V4.33、V4.34）。
- 调整短篇小说「审校不通过打回重写」的回环、定稿提示词或 `short_story` 安装脚本：读 V4.37。
- 修改 client-ui 的 SSG 构建 / 静态分发，或接入 / 排查测试用 SSO IdP（`user01` / `admin`，口令 `666666`）：读 V4.38。
- 改管理端「外观偏好」页的保存方式（下拉即保存 / 自动保存的并发与回滚）：读 V4.39。
- 改管理端外壳的滚动方式（侧栏独立滚动 / 内容区滚动 / 顶栏常驻），或「为什么整页不再一起滚」：读 V4.40。
- 排查 SSO 的 `admin` 在「权限管理」保存不了、内置角色默认权限（`DEFAULT_POLICIES`）或权限树组件权限：读 V4.41。
- 涉及租户口径（`tenant_id`、`X-Tenant-ID`、权限绑定作用域）的历史阅读：先读 [V4.24 发布说明](../../docs/design/README.md#发布说明单租户收敛v424)——多租户已整体删除。
- 修改 studio 契约：同时读 [V4 调用侧](v4-tools-skills.md) 和 [studio 服务侧](../../services/studio/design/v4-current.md)。
