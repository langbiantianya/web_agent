# 设计文档总目录

这里是项目设计文档的唯一入口。设计按产品迭代版本拆分，先读本页确认版本边界，再进入对应版本；未完成事项统一维护在 [TODO.md](TODO.md)，不再散落在各版本正文中。

## 当前状态

| 项 | 当前版本 | 状态 |
| --- | --- | --- |
| web_agent 主服务 | V4.17 | 基础实现完成 |
| 客户端账号与管理账号分离 | V4.11 | 管理面路由迁到 admin-web；客户端账号在数据库层读不到管理域表 |
| 后台前端迁移（SvelteKit） | V4.10 | **已完成**（阶段 A–E + 收尾）：登录页、业务页、错误页与工作流画布全部由 SvelteKit 渲染，**Python 不再渲染任何前端页面**；客户端验证台也迁到 `services/client_ui`；鉴权与授权仍只在 Python 侧 |
| admin-ui 改为 SSG，由 admin-web 同源托管 | V4.12 | **已完成**：admin-ui 构建为纯静态站点（预渲染 HTML 壳 + `200.html` 回退），由 admin-web 的 `routes/admin_ui.py` 在 `/admin` 下同源分发；浏览器直接调 `/admin/api/*`，校验全部归后端；admin-ui 不再是独立容器/端口 |
| Agent 运行时上下文（时间感知 / 裁剪 / 工具收尾） | V4.13 | **已完成**：节点执行时注入一条运行时上下文 system 消息（当前时间 + 知识截止提醒 + 有工具时的使用准则）；上下文裁剪保留全部 system 指令、只裁历史；工具轮次最后一轮用 `tool_choice="none"` 强制收尾 |
| 智能体工作流化与页面权限树 | V4.14 | **已完成**：`agent.workflow_code` 把智能体绑到一条编排工作流（会话可按 `agent_code` 进入，被绑为编排的工作流不可删/停用）；页面权限配置改为「导航分组 → 页面 → 权限」三层权限树，整树原子保存 |
| Agent 运行时组合、渐进技能与长会话记忆 | V4.15 | **已完成**：节点级 `agentOverrides` 让同一 Agent 在不同步骤可特化；技能支持目录 + `skill_read` 渐进披露；超预算会话生成滚动摘要并保留最近原文；模型参数与工具轮次可配置 |
| 常用 Agent 工作流模板 | V4.16 | **已完成**：新建工作流可直接选择单步、计划-执行-总结、初稿-优化、并行评审、人工审批五类骨架，创建后进画布继续编辑 |
| JSON Schema 校验与上游结构化字段 | V4.17 | **已完成**：模型输出按 Schema 服务端校验，不合规触发节点重试；下游模板可用 `{{upstream.<outputKey>.<field>}}` 读取上游 JSON 字段 |
| 智能体配置表单与工具配置页 | V4.22 | **已完成**：智能体表单分六节、每个输入旁 `?` 悬浮显示说明与示例；工具与技能改为带搜索的下拉多选（候选项来自已有配置）；新增 `/admin/tools` 工具配置页（`tool_setting` 开关，停用后不能再绑给智能体） |
| studio 代码执行工具与工具配置页 studio 分组 | V4.23 | **已完成**：新增可选工具 `run_code`（模型现场写代码 → studio fast 档）；管理端启动期也探活 studio，`skill_exec` / `run_code` 在工具配置页与智能体表单里以「Studio 代码执行」分组出现（不可用时置灰）；端到端验证智能体调用技能与工具 |
| 单租户收敛 | V4.24 | **已完成**：全仓删除多租户——各表 `tenant_id` 列与索引、`binding_scope`、Casbin 租户域、`?tenantId=` 与 `X-Tenant-ID` 全部移除；权限绑定只留全局，内置角色 `tenant_admin` 改名 `admin`，客户端可见范围改为全局；迁移 `0031_drop_tenant` 不可逆，预检脚本 `scripts/tenant_preflight.py` 保留 |
| 标准技能包（zip）导入与技能配置流程 | V4.25 | **已完成**：`parse_skill_package` 认标准目录包（`<name>/SKILL.md` + `scripts/` `references/` `assets/`，可外层套目录，目录名须等于 `name`）；管理面新增 `/admin/api/skills/import/preview`、`/admin/api/skills/import`（overwrite 覆盖导入）与 `/admin/api/skills/{code}/resources` 上传 / 删除；`/admin/skills` 改为「上传预览 → 导入 → 编辑（含运行档与资源）」 |
| Skill CLI 执行（复用 studio） | V4.26 | **已完成**（V4.27 修订）：按 SKILL.md 正文里写的相对路径执行 `scripts/` 下的脚本；`ExecRequest.files` 携带 `scripts/`、`assets/` 多文件运行包（64 文件 / 1 MiB 上限），fast 与 isolated 都在技能根临时目录还原（含 `PYTHONPATH`）；无扩展名脚本按 shebang 白名单识别 python / bash / node。原先自创的 `metadata.cli-entry` 已在 V4.27 移除 |
| Agent Skills 规范一致性 | V4.27 | **已完成**：对齐 agentskills.io 规范与参考实现 `skills-ref validate`——frontmatter 只允许规范六字段并按原文约束校验、name 支持 Unicode 小写字母数字并做 NFKC、`allowed-tools` 统一空格分隔、资源路径放开 Unicode/空格（仍挡路径安全问题）、导出改为 `<name>/SKILL.md` 标准目录包、progressive 目录为 `<available_skills>`、`skill_read` 返回 `<skill_content>` + `<skill_resources>` 清单；删除 `metadata.cli-entry`（`skill_exec.script` 必填） |
| 短篇小说多智能体工作流 | V4.29 | **已完成**：工作流模板 `short_story`（设定 → 人工确认 → 写作 → 审校 → 排版）与管理端模板下拉入口；安装脚本 `scripts/install_short_story_workflow.py` 幂等装入四个专用智能体 + 审批节点的工作流 `short_story` 并绑定入口智能体；排版技能 `short-story-typesetter` 是标准 Agent Skills 目录包（`SKILL.md` + `scripts/format_markdown.py`），排版智能体 `skill_read` → `skill_exec` 生成带 YAML frontmatter 的 Markdown 文件；并给 §20 敏感词过滤补上 studio 执行类工具（`skill_exec` / `run_code`）的例外——模型自产内容经沙箱脚本回传不再重筛，MCP 工具结果仍照旧筛查 |
| 工具停用开关对客户端只读 | V4.30 | **已完成**：`tool_setting` 从管理域挪到客户端域（`CLIENT_DOMAIN_TABLES`）并列入 `CLIENT_READONLY_TABLES`——运行期 `app/core/tools.py::_disabled_tool_names` 用客户端账号读得到停用开关，写仍只在管理端「工具配置」页；客户端授权只有 `SELECT`，不再出现 `permission denied for table tool_setting` 的兜底失效与告警刷屏 |
| 客户端模拟 SSO（测试 / 演示） | V4.31 | **已完成**：`MOCK_SSO_ENABLED=true` 时 `/api/auth/providers` 多出 `kind=mock` 合成项，`POST /api/auth/mock/login` 用固定账号口令（`MOCK_SSO_USERNAME` / `MOCK_SSO_PASSWORD`，默认 `user01` / `666666`）直接建本地用户与服务端会话（同一套 `user_session` + `wa_session`/`wa_csrf` Cookie）；默认关闭、跨站 Origin 403；未登录首屏只探活 `/api/health`，不再把 401「请先登录」误报成「后端不可用」 |
| 上下文裁剪保留当前输入 | V4.32 | **已完成**：`AgentRunner._trim_to_budget` 在工具轮次之后不再把 user 输入（节点输入）挤掉——最后一条 user 消息所在的轮与最后一轮无条件保留，其余历史从新到旧补到预算；修复短篇小说排版节点第 2 轮丢失 `## final_story`、回复「输入里没有定稿正文」的问题（`skill_read` 之后输入被裁） |
| 工作流编排：用户交互 / 驳回打回 / 调度智能体 | V4.33 | **已完成**：节点类型加 `interact`（挂起给选项 + 可选自由填写，`run_user_input` 表 + `interact_required` / `interact_answered` 事件 + `GET/POST /api/runs/{id}/interaction`）与 `dispatcher`（强制 JSON `{"next": id\|END}`，出边即候选名单）；`approval.rejectTarget` 把驳回意见打回指定节点重做（不再一律终止）；环放行判据 = 环上有回路控制节点，`maxLoops`（默认 3）限同节点执行次数，超限抛 `LoopLimitExceeded`；画布与客户端卡片同步支持，短篇小说模板 confirm 驳回打回设定节点 |
| 客户端验证台 SSG + 独立 SSO IdP | V4.38 | **已完成**：`services/client_ui` 改 `adapter-static` 预渲染（根路径、`paths.relative=false`、`200.html` 回退、CSP meta），由 `app/api/routes/client_ui.py` 同源分发；删除 `client-ui` Node 网关容器与 `ORIGIN` / `CLIENT_ALLOWED_ORIGINS` / `CLIENT_API_BASE_URL`，`web-client` 直接占宿主 8000；新增独立 `services/sso_idp`（OIDC 授权码 + PKCE S256 + RS256/JWKS，固定账户 `user01` / `admin`，口令 `666666`）与 `scripts/install_sso_idp_provider.py` |
| 管理端「外观偏好」下拉即保存 | V4.39 | **已完成**：`services/admin_ui` 的外观偏好页删掉「保存变更」按钮——三个下拉框一改就立即预览并自动 `PUT /admin/api/preferences`（串行保存 + 在途改动合并 + 失败回滚到最近落库值），后端白名单校验、`version+1` 与审计不变 |
| 管理端外壳独立滚动 | V4.40 | **已完成**：`services/admin_ui` 根布局外壳 `min-h-screen` → `h-screen overflow-hidden`；内容 `<main>` 加 `min-h-0 flex-1 overflow-y-auto overscroll-contain` 成为唯一纵向滚动容器（顶栏在它外面常驻），`Sidebar` 的 `<aside>` 加 `overflow-y-auto overscroll-contain` 自己滚；文档本身不再滚动 |
| 内置 admin 角色可管理角色权限 | V4.41 | **已完成**：`DEFAULT_POLICIES` 给 `role:admin` 补 `casbin.role_read` / `casbin.role_manage`（权限管理页组件 `permission_tree` / `role_list` 的所需权限）；迁移 `0033` 给存量库按需补写并 `authz_policy_version + 1`；`role:admin` 的必须保留守卫加上 `casbin.role_manage` |
| 管理端 P0 安全网 | 阶段 1（随 V4.24，2026-12-28） | **已完成**：破坏性操作二次确认（`askConfirm`）、提交按钮 busy 与成功 toast（`toast.*`）、离开脏表单/脏画布确认（`DirtyGuard` + `trackFormDirty`/`setDirtyProbe`）、撤销条改常驻撤销 toast（去 `?undo=`）、权限页草稿隔离、结构守卫 `tests/test_admin_ui_safety_guards.py`；用法见 [admin-ui README「安全网」](../../services/admin_ui/README.md)，规格归档在 [archive/specs](../archive/specs/2026-12-27-admin-ui-usability-and-tenant-removal-design.md)；遗留见 [TODO](TODO.md) |
| Agent JSON 输出契约 | V4.9 | 输出格式配置、Schema 语法/实例校验、提示词层约束、上游 JSON 字段寻址已落地 |
| 用户 OAuth 与会话历史归属 | V4.6 | OIDC、会话与所有权隔离已通过真 PostgreSQL 验证；V4.38 起有独立测试用 SSO IdP 验证真实 OIDC 授权码 + PKCE 链路（生产 IdP 仍按环境配置） |
| Workflow 可视化编排 | V4.8 | 拖拽画布、属性检查器、实时校验端点、撤销重做与自动布局已落地 |
| 独立 admin-web 与管理员体系 | V4.7 | 独立 admin-web 容器、两种管理员 Session、Casbin、平台超级管理员、UI 权限、三主题、通知、审计、六类业务管理页、动态 OAuth Provider 配置和首次安装 owner 日志初始化已落地；旧管理员 API Key 管理栈已退役。V4.7 的 Ludic 渲染层已在 V4.10 收尾时迁到 `services/admin_ui` |
| 生产恢复与沙箱治理 | V4.5 | 已实现并完成真 PostgreSQL / Docker 验证 |
| MCP 工具 | V4 | 已实现 |
| Skill 指令包与资源工具 | V4 | 已实现 |
| studio fast 档 | V4 | 已实现并验证 |
| studio isolated Docker 档 | V4 / Phase 1 | 已实现并在真 Docker 验证 |
| LLM 接口配置与故障切换 | V4.1 | 已实现 |
| PostgreSQL 持久化后端 | V3 / V4.4 | 18.6 已部署；迁移、并发、崩溃恢复、逻辑备份恢复和 PgBouncer 事务池验证通过 |
| PostgreSQL 物理备份与 PITR | V4.5 | 全量、增量、WAL 归档和隔离时间点恢复已验证 |
| sandbox 安全与成本 | V4.5 | 自定义 seccomp、共享 dispatcher 配额、cgroup 资源指标已验证 |

代码、proto 和自动化测试是最终事实来源；设计文档解释边界、取舍和演进原因。若文档与可执行契约冲突，以 `proto/` 与测试为准，并同步修正文档。

## 文档地图

### 主服务

| 文档 | 内容 |
| --- | --- |
| [主服务设计索引](../../app/design/README.md) | V1–V4.17 的阅读顺序与章节映射 |
| [V1：单实例基础版](../../app/design/v1-foundation.md) | 目标、架构、持久化、SSE、线性 Agent 流水线 |
| [V2：多实例与 LangGraph](../../app/design/v2-multi-instance.md) | Redis Stream/Pub/Sub、租约、LangGraph 替换自研控制流 |
| [V3：编排、审批、工具与安全](../../app/design/v3-orchestration.md) | DAG、条件边、人工审批、工具闭环、PostgreSQL、敏感内容过滤 |
| [V4：MCP、Skill 与脚本执行](../../app/design/v4-tools-skills.md) | MCP、Skill、studio 调用侧、真实验收 |
| [V4.1：数据库 LLM 接口与故障切换](../../app/design/v4.1-llm-endpoints.md) | 多接口优先级、加密 Key、失败切换 |
| [V4.2：后台治理与运行期维护](../../app/design/v4.2-admin-maintenance.md) | Skill 后台、MCP 空闲回收、checkpoint 孤儿清理、测试隔离 |
| [V4.3：工具审计与结果持久化](../../app/design/v4.3-tool-audit.md) | 独立工具审计账本、脱敏与限长结果、管理员查询、保留期清理 |
| [V4.4：治理、审批与运行时收口](../../app/design/v4.4-governance-runtime.md) | 数据库管理员与角色、Skill 生命周期、会签超时、工具策略、MCP 动态资源、Trace、取消、配额与指标 |
| [V4.5：备份恢复、沙箱准入与成本闭环](../../app/design/v4.5-recovery-governance.md) | PostgreSQL PITR、自定义 seccomp、跨 studio 准入、真实资源成本、MCP OAuth 机器身份 |
| [V4.6：用户 OAuth 登录与会话历史归属](../../app/design/v4.6-user-oauth-conversation.md) | OIDC、服务端会话、用户身份绑定、conversation owner、越权防护与迁移 |
| [V4.7：独立 admin-web、Casbin RBAC 与 Ludic SSR](../../app/design/v4.7-oauth-admin.md) | 独立容器、OAuth 管理员、账号密码超级管理员、Casbin、页面/组件权限与三主题 |
| [V4.8：Workflow 可视化编排器](../../app/design/v4.8-workflow-visual-editor.md) | 拖拽画布编排、节点 `label`、definition 顶层 `layout` 坐标、服务端校验端点与结构化问题定位、撤销重做与自动布局 |
| [V4.9：Agent JSON 响应值配置](../../app/design/v4.9-agent-json-response.md) | 输出格式（text/json）、JSON Schema、提示词层硬约束与服务端解析校验 |
| [V4.10：后台前端迁移到 SvelteKit](../../app/design/v4.10-sveltekit-admin-ui.md) | SvelteKit 3 + Svelte 5 runes + Tailwind 4、管理面 JSON API、鉴权转发契约、i18n 词典、A–E 迁移阶段与收尾（**Python 不再渲染任何页面**，客户端验证台也迁到 `services/client_ui`） |
| [V4.11：客户端账号与管理账号的权限域分离](../../app/design/v4.11-account-separation.md) | 路由分域、管理面路由迁到 admin-web、数据库权限域分离与默认权限收回 |
| [V4.12：admin-ui 改为 SSG，由 admin-web 同源托管](../../app/design/v4.12-admin-ui-ssg.md) | SvelteKit `adapter-static` 预渲染、`200.html` 回退、`routes/admin_ui.py` 静态分发规则、浏览器直连 `/admin/api/*`、校验全部归后端、单容器部署 |
| [V4.13：Agent 运行时上下文与工具闭环收尾](../../app/design/v4.13-agent-runtime-context.md) | 节点级运行时上下文（当前时间、知识截止提醒、工具使用准则）、system 指令不被裁剪、最后一轮 `tool_choice="none"` 强制收尾 |
| [V4.14：智能体工作流化与页面权限树](../../app/design/v4.14-agent-workflow-and-permission-tree.md) | `agent.workflow_code` 编排绑定与 `agent_code` 会话入口、被绑工作流不可删/停用；页面权限三级树（导航分组 → 页面 → 权限）、三态半选与整树原子保存 |
| [V4.15：Agent 运行时组合、渐进技能与长会话记忆](../../app/design/v4.15-agent-runtime-composition.md) | 节点级 `agentOverrides`、技能渐进披露与 `skill_read`、会话滚动摘要、Agent 模型参数/轮次预算 |
| [V4.16：常用 Agent 工作流模板](../../app/design/v4.16-agent-workflow-templates.md) | 新建工作流选择常用多节点骨架，后端展开并校验 |
| [V4.17：JSON Schema 服务端校验与上游结构化输出](../../app/design/v4.17-json-schema-and-upstream-fields.md) | Schema 语法/实例校验、失败重试策略、`upstream_json` 状态与 `{{upstream.<outputKey>.<field>}}` 寻址 |
| [V4.23：studio 代码执行工具与工具配置页 studio 分组](../../app/design/v4.23-studio-code-tools.md) | `run_code`（模型现场写的代码交给 studio fast 档）、管理端探活 studio、工具目录 `source=studio` 三态与可用性、端到端验证 |
| [V4.25：标准技能包（zip）导入与技能配置流程](../../app/design/v4.25-skill-package-import.md) | Agent Skills 目录包归一、zip 预览 / 导入 / 覆盖导入、技能资源上传删除、表单补齐 license / compatibility / 运行档 |
| [V4.26：Skill CLI 执行（复用 studio）](../../app/design/v4.26-skill-cli.md) | `ExecRequest.files` 多文件运行包（`scripts/`、`assets/`）、shebang 推断、fast / isolated 双档还原（V4.27 移除了 `metadata.cli-entry`） |
| [V4.27：Agent Skills 规范一致性](../../app/design/v4.27-agent-skills-spec.md) | frontmatter 字段全集与约束、Unicode name + NFKC、`allowed-tools` 空格分隔、目录包导出、`<available_skills>` / `<skill_content>` 渐进披露、移除自定义 CLI 入口 |
| [V4.29：短篇小说多智能体工作流](../../app/design/v4.29-short-story-workflow.md) | 模板 `short_story`、审批确认闸门、四智能体实例安装脚本、标准排版技能（`scripts/format_markdown.py`）与 Markdown 产物 |
| [V4.30：工具停用开关对客户端只读](../../app/design/v4.30-tool-setting-client-readonly.md) | `tool_setting` 划回客户端域并只读（`CLIENT_READONLY_TABLES`）、运行期停用兜底恢复、升级后由管理容器启动时的权限域分离自动补 `SELECT` |
| [V4.31：模拟 SSO 与未登录首屏修正](../../app/design/v4.31-mock-sso.md) | 固定账号（`user01` / `666666`）的模拟 SSO 登录、默认关闭的边界（`MOCK_SSO_ENABLED`）、client_ui 登录表单与未登录首屏修正 |
| [V4.32：上下文裁剪不再挤掉当前输入](../../app/design/v4.32-trim-keeps-current-input.md) | 工具往返之后裁剪丢 user 输入（`## final_story` 不见了）；修法：当前输入与最近一轮无条件保留、其余按预算从新到旧补；按出事会话的真实数据重放验证 |
| [V4.33：用户交互节点、审批驳回打回、调度智能体](../../app/design/v4.33-interact-dispatch-reject-loop.md) | 四种节点类型（agent / approval / interact / dispatcher）、`rejectTarget` 隐式回边、dispatcher 强制 JSON 决策、受控的环 + `maxLoops`、`run_user_input` 迁移 0032、画布与客户端卡片 |
| [V4.34：并行节点与循环到条件退出](../../app/design/v4.34-parallel-node-and-conditional-loop.md) | 第五种节点 `parallel`（分叉 / 汇聚网关）、入度 ≥2 节点 `defer=True` 让汇聚只跑一次、条件环放行（环上有 `when` 边）、回边不算汇聚入边、`when` 加 `visits.<节点id>` 计数、模板 `loop_until_pass` |
| [V4.35：调度节点的「候选下一步」](../../app/design/v4.35-dispatcher-candidate-picker.md) | 调度节点检查器的候选下一步区块（一行一个候选 + 下拉框加候选，加 / 移 = 加 / 删无条件出边）、画布副标题报候选数、调度指令里每个候选带一句「它负责：…」（节点 prompt 首行，agent 型候选退到 Agent 的 description） |
| [V4.36：又一批常用工作流模板](../../app/design/v4.36-more-workflow-templates.md) | 再加 5 个模板（共 13 个）：`parallel_debate` 辩论、`translate_review` 翻译校对、`meeting_minutes` 会议纪要、`approval_rework` 审批驳回打回、`triage_dispatch` 工单分拣 |
| [V4.37：短篇小说流程优化](../../app/design/v4.37-short-story-review-loop.md) | 审校只输出「结论：通过 / 不通过」+ 修改意见；不通过且 `visits.review < 3` 打回 `write` 重写，通过或到 3 轮上限进 `finalize` 产出干净 `final_story` → `format`；无新原语 / 无迁移 |

| [V4.38：client-ui 改为 SSG + 独立测试用 SSO IdP](../../app/design/v4.38-client-ui-ssg-and-sso-idp.md) | client-ui 改 SvelteKit SSG（`adapter-static`，根路径 + `200.html` 回退），由客户端服务同源分发、删掉 Node 网关容器；新增独立 `services/sso_idp` 测试 IdP（`user01` / `admin`，口令 `666666`，OIDC + PKCE + RS256/JWKS）验证 admin 与 client 的 SSO |

### studio 服务

| 文档 | 内容 |
| --- | --- |
| [studio 设计索引](../../services/studio/design/README.md) | 服务侧阅读入口 |
| [V4：studio 当前服务设计](../../services/studio/design/v4-current.md) | gRPC、fast/isolated、加固、部署、故障与验证 |
| [studio 使用说明](../../services/studio/README.md) | 启动、配置、源码索引 |

### 配套设计

| 文档 | 内容 |
| --- | --- |
| [主服务概览](../../app/README.md) | 面向开发和运维的当前系统总览 |
| [API 说明](../../app/api/README.md) | HTTP、SSE 与前端接入 |
| [核心运行时说明](../../app/core/README.md) | Workflow、AgentRunner、工具和状态管理 |
| [服务拓扑](../../services/README.md) | web_agent、studio、dispatcher、sandbox 的信任边界 |
| [部署说明](../../deploy/README.md) | Docker Compose 与安全配置 |
| [性能报告](../../scripts/PERFORMANCE.md) | 容量实测与成本模型 |
| [测试策略](../../tests/README.md) | 测试层次与集成验证 |
| [测试文档索引](../testing/README.md) | 测试说明、端到端验收手册与历史评审记录的去向 |
| [历史实施计划](../archive/plans/README.md) | 已完成迭代的原始任务记录，不是当前 TODO |

## 版本演进

版本页把原大文档按轮次切片：V1 保存稳定基础章节，后续页面保存当轮增量与实施记录。
基础章节仍描述当前有效行为，不是冻结的历史快照；章节编号沿用拆分前文档，避免已有讨论和
测试引用失效。

| 版本 | 新增 | 替换或修正 | 状态 |
| --- | --- | --- | --- |
| V1 | FastAPI、MySQL/PostgreSQL/SQLite 持久化、SSE 续传、线性 Agent 流水线、run/event/message 模型 | 建立单实例基线 | 已完成 |
| V2 | Redis Pub/Sub、Redis Stream 回放、归属租约、取消通道、LangGraph 控制流 | 自研线性控制流被 LangGraph 替换；Redis 模式下不再依赖 `hub.flush()` 保证尾部事件 | 已完成 |
| V2-b | 图节点执行与图连线解耦，显式 `edges` | V1 按节点声明顺序串联的做法退出主路径 | 已完成 |
| V3 | DAG、条件边、并行 reducer、人工审批、工具调用闭环、PostgreSQL 适配、容量实测 | 审批节点不再用特殊 Agent code 冒充；条件与 DAG 错误前移到配置期 | 已完成 |
| V3.4 | 字符 n-gram 逻辑回归敏感内容过滤、API 与 LLM 双防线 | 不再依赖关键词表作为唯一拦截手段 | 已完成 |
| V4 | MCP stdio/Streamable HTTP、MCP 工具目录、Skill 指令包、`skill_resource`、`skill_exec` | 工具来源不再局限于代码注册表；MCP 不再使用已废弃的 HTTP+SSE 双端点传输 | 已完成 |
| V4 isolated | studio → dispatcher → 一次性 sandbox、档位能力协商、独立并发池、真 Docker 加固和五场景验证 | isolated 不再只是骨架；禁止静默降级到 fast | Docker 已完成 |
| V4.1 | 独立 `llm_endpoint` 配置表、加密 Key、优先级排序、请求失败自动切换 | 模型接口地址与 Key 不再要求绑定在单个 Agent 上；新配置优先于兼容字段 | 已完成 |
| V4.2 | Skill 管理后台、导入风险与运行档展示、`allowed-tools` 差异提示、MCP 空闲回收、checkpoint 孤儿清理 | 基础设施与 API 已有但缺少运营入口或周期治理；gRPC 测试污染固化在测试入口处理 | 已完成 |
| V4.3 | `tool_call_audit` 独立审计账本、参数与结果脱敏、管理员查询、保留期清理 | 工具结果不再只能依赖事件摘要与节点调用清单回看；审计写入与业务事务解耦 | 已完成 |
| V4.4 | 数据库管理员/角色/租户、Skill 草稿发布归档与二进制回滚、审批会签超时、工具级策略、MCP resources/prompts 与动态通知、W3C Trace、sandbox 取消/指标/技能配额/摘要校验 | 共享管理员 Key 替换为“环境引导 Key + 数据库用户”；Skill 硬删除改为软删除；二进制只存摘要改为可回滚快照；单审批人改为会签；MCP 只接 tools 扩展为 resources/prompts；取消从进程边界贯通到容器 | 已完成 |
| V4.5 | PostgreSQL 全量/增量备份与 PITR、自定义 seccomp、共享 dispatcher 租约配额与预算、cgroup 真实 CPU/内存指标、MCP OAuth 机器身份 | `backup_label` 作为备份识别依据改为显式标记；seccomp 文件路径改为内联 JSON；实例内配额改为共享 dispatcher 准入；静态 MCP header 扩展为可刷新 OAuth | 已完成 |
| V4.6 | 用户 OIDC 登录、本地 `app_user`、服务端 cookie session、PKCE/state/nonce、conversation owner 隔离 | 客户端提交 `user_id` 改为认证主体派生；OAuth token 不进入浏览器存储；消息、run、审批和 SSE 统一按会话 owner 授权 | 基础实现与真 PostgreSQL 验证完成；真实 IdP 与存量迁移待完成 |
| V4.7 | 独立 `admin-web` 容器、OAuth `admin_user`、`super_admin_account`、Casbin RBAC、Ludic SSR、页面/组件权限、三主题、密码轮换、通知、审计、业务管理页、动态客户端/管理端 OAuth Provider 和首次安装 owner 日志初始化 | 后台不再挂载到客户端进程；客户端管理 API 改用两种后台 Session 与 Casbin；Provider 从管理端动态维护并按登录用途分别过滤；首次安装无需邮件/短信即可输出一次随机 owner 密码；旧 `X-Admin-Key` 和数据库管理员 Key 退役 | 已实现 |
| V4.8 | `/admin/workflows` 可视化拖拽编排：画布与连线、属性检查器、实时校验端点、撤销重做、整理布局与适应画布、结构化图校验的节点/边定位 | 工作流配置从手写 JSON 改为画布编辑；图规则仍是 `app/core/workflow_def.py` 一份实现，节点级 `label` 与顶层 `layout` 挂在既有 JSON 列上，不新增迁移、不引入前端构建链。同版本管理端后端按业务域拆成 `routes/` 与 `views/` 两个包，`app.py` 只留应用装配（行为由元素树快照 + 路由表快照 + 结构契约测试锁定，注册顺序不变） | 已实现 |
| V4.9 | Agent 输出格式（text/json）、可选 JSON Schema、提示词层硬约束与服务端解析校验 | 「配了 JSON 就一定拿得到 JSON」由服务端保证；不引入 `response_format` 请求参数以兼容非 OpenAI 端点 | 已实现 |
| V4.10 | 后台前端迁移到 SvelteKit 3 + Svelte 5 runes + Tailwind 4，Python 侧新增管理面 JSON API；客户端验证台迁到 `services/client_ui` | 手写 DOM JS 与 283 个 CSS 变量换成型别化的组件与语义令牌；鉴权、CSRF、Casbin 判定与审计仍只在 Python 侧，浏览器不直连管理端；收尾后 **Python 不再渲染任何页面**（无 `views/`、无 `/admin/static`） | 已完成（A–E + 收尾） |
| V4.11 | 客户端账号与管理账号的权限域分离：管理面路由迁到 admin-web、客户端库账号收回管理域表权限 | 客户端进程不再挂载管理面路由；两个数据库账号各管一域；存量无主会话收紧为必填并配迁移工具 | 已完成 |
| V4.12 | admin-ui 改为纯静态站点（SvelteKit SSG），静态产物随 admin-web 镜像同源分发；浏览器直连 `/admin/api/*`，原前端复制的校验全部归后端 | admin-ui 不再是独立 Node 容器/网关；不再需要 `ORIGIN` / `ADMIN_API_BASE_URL` / `ADMIN_ALLOWED_ORIGINS`；页面地址回的是构建产物原文（无扩展名回退 `200.html`） | 已完成 |
| V4.13 | Agent 运行时上下文（当前时间、知识截止提醒、工具使用准则）、裁剪保留全部 system 指令、工具轮次最后一轮 `tool_choice="none"` 强制收尾 | 不再只靠 `system_prompt` 静态文本；`now` 工具从「要勾才有」变成「总是知道现在」；技能与 JSON 契约不再被上下文裁剪裁掉；最后一轮从「希望别要工具」变成「不许要工具」 | 已完成 |
| V4.14 | 智能体工作流化（`agent.workflow_code` 绑定编排、`agent_code` 会话入口、被绑工作流不可删/停用）与页面权限树（导航分组 → 页面 → 权限，三态半选、整树原子保存） | 智能体从「一条提示词」变成「指令 + 能力 + 编排」；页面权限配置换成常见 admin 后台的权限树形态，整棵树一次保存、校验全在后端 | 已完成 |
| V4.15 | Agent 运行时组合、渐进技能与长会话记忆 | 节点级 `agentOverrides`、`skill_read` 按需读技能、`conversation.context_summary` 滚动摘要、模型参数与工具轮次预算；校验仍在后端 | 已完成 |
| V4.16 | 常用 Agent 工作流模板 | 新建工作流可选五类常用骨架；模板定义在后端，创建后可在画布继续调整 | 已完成 |
| V4.17 | JSON Schema 校验与上游结构化字段 | 不合 Schema 触发节点重试；`upstream_json` 保存解析结果，模板可按 `upstream.<outputKey>.<field>` 取字段 | 已完成 |
| V4.23 | studio 代码执行工具 `run_code` 与工具配置页 studio 分组 | 模型现场写的代码走 studio fast 档；管理端与客户端同一份 studio 可用性判断，工具目录新增 `studio` 来源与可用状态 | 已完成 |
| V4.24 | 单租户收敛：删除各表 tenant_id 列与索引、Casbin 去域（r/p/g 无域）、权限绑定只留全局、内置角色 tenant_admin 改名为 admin、移除 ?tenantId= 与 X-Tenant-ID、客户端可见范围改为全局 | 平台语义为单租户：所有用户可见全部 Agent / 工作流 / 技能 / MCP 服务器；迁移 0031_drop_tenant 不可逆 | 已完成 |
| V4.25 | 标准技能包（zip）导入与技能配置流程 | 标准 Agent Skills 目录包可导入（预览不落库、默认草稿 + 停用、撞码需显式覆盖）；资源可上传 / 删除；表单可配 license / compatibility / 运行档；校验全部在后端 | 已完成 |
| V4.26 | Skill CLI 执行（复用 studio） | 按 SKILL.md 正文的相对路径执行 `scripts/` 脚本；`ExecRequest.files` 携带 `scripts/`、`assets/` 运行包；fast / isolated 都在技能根临时目录还原并执行 | 已完成 |
| V4.27 | Agent Skills 规范一致性 | 对齐官方规范与 `skills-ref validate`；标准目录包导出；`<available_skills>` 目录与 `<skill_content>` 激活结果；删除自创的 `metadata.cli-entry` | 已完成 |
| V4.29 | 短篇小说多智能体工作流 | 模板 `short_story` + 安装脚本装入四智能体实例：设定 → 用户确认（审批节点）→ 写作 → 审校 → 排版；排版智能体调 `skill_read` / `skill_exec` 跑标准技能输出 Markdown 文件 | 已完成 |
| V4.30 | 工具停用开关 `tool_setting` 对客户端只读 | `tool_setting` 从管理域挪到客户端域（`CLIENT_DOMAIN_TABLES` + `CLIENT_READONLY_TABLES`）：运行期 `_disabled_tool_names` 的「停用工具」兜底恢复生效，客户端只有 `SELECT`，写仍只在管理端 | 已完成 |
| V4.31 | 模拟 SSO（测试 / 演示环境）+ 未登录首屏修正 | `MOCK_SSO_ENABLED=true` 时登录页出现「模拟 SSO」：固定账号 `user01` / `666666` 直接建立本地用户与服务端会话（只假身份来源，会话/Cookie/鉴权不动）；默认关闭、跨站 Origin 403；client_ui 未登录只探活 `/api/health`，不再误报「后端不可用：请先登录」 | 已完成 |
| V4.32 | 上下文裁剪保留「当前输入」与最近一轮 | `_trim_to_budget` 旧算法只按「离现在最近」从后往前凑：节点调过一次工具后，user 输入排在工具往返之前反而被裁掉（短篇小说排版节点因此看不到 `## final_story`）。改为当前输入必留、最近一轮必留、其余历史按预算从新到旧补 | 已完成 |
| V4.33 | 用户交互节点 / 审批驳回打回 / 调度智能体 | 新增节点类型 `interact`（选项 + 自由填写，挂起等回答）与 `dispatcher`（模型输出 `{"next": …}` 选下一站或 END，出边即候选）；`approval.rejectTarget` 把驳回意见打回指定节点而不是终止 run；环只放行「环上有回路控制节点」的受控回路，`maxLoops` 限同一节点执行次数（超限 `LoopLimitExceeded`）；迁移 0032 建 `run_user_input` 并放开 `run_approval` 的 `(run_id,node_id)` 唯一约束 | 已完成 |
| V4.34 | 并行节点 / 循环到条件退出 | 新增节点类型 `parallel`（并行分叉 / 汇聚网关，不调模型）；入度 ≥2 的节点 `add_node(..., defer=True)`，修复分支不等长时汇聚节点被触发两次；环放行判据加「环上有 `when` 条件边」，回边不再算汇聚入边；`when` 作用域加 `visits.<节点id>`；`parallel_review` 模板改显式并行节点，新增 `loop_until_pass` 模板；无数据库迁移 | 已完成 |
| V4.35 | 调度节点候选下一步更好选 | 调度节点检查器新增「候选下一步」区块：列出当前候选（可移除），下拉框把还没连的节点加成候选（等价于加一条无条件出边），检查器签名算上候选集合、画布副标题报候选数；`_dispatch_instruction` 给每个候选多带一句「它负责：…」（候选节点 prompt 首个有效行；agent 型候选没写 prompt 时退到 Agent 的 description；截断 60 字）并明确「从候选里选一个」；无数据库迁移 | 已完成 |
| V4.36 | 又一批常用工作流模板 | 模板 8 → 13：`parallel_debate`（显式 parallel 分叉 / 汇聚 + 裁判）、`translate_review`（翻译 → 校对 → 定稿）、`meeting_minutes`（要点 → 待办 → 纪要成稿）、`approval_rework`（审批节点 `rejectTarget: draft` 驳回打回重做，最多 3 轮）、`triage_dispatch`（dispatcher 三选一：退款 / 技术支持 / 其他）；只加模板数据与测试，无新节点类型、无迁移 | 已完成 |
| V4.37 | 短篇小说流程优化 | `short_story` 模板 / 安装脚本：设定 → 人工确认 → 写作 ↔ 审校 → 定稿 → 排版；审校只出「结论：通过 / 不通过」+ 修改意见（不重写全文），不通过且 `visits.review < 3` 走条件边打回 `write` 重写，通过或 3 轮上限进 `finalize` 产出干净 `final_story` 再 `format`；`finalize` 复用审校 Agent + 节点级 replace prompt；仍为 4 个专用智能体，无运行时改动、无迁移 | 已完成 |
| V4.38 | client-ui 改为 SSG + 独立测试用 SSO IdP | `services/client_ui` 从 adapter-node 换成 adapter-static（根路径、`paths.relative=false` 让 `200.html` 回退页也能用绝对资源路径、CSP meta、`ssr=false` + `prerender=true`），删 `hooks.server.ts` / `lib/server` / 网关测试 / 独立 Dockerfile；`app/api/routes/client_ui.py` 最后注册兜底路由：`/` → `index.html`、无扩展名 → `200.html`、带扩展名 miss → 404、后端前缀 → JSON 404、目录穿越拒绝、`_app/immutable` 长缓存；`app/main.py` 加安全头中间件（HTML 只补 `frame-ancestors`）；compose 删 `client-ui`、`web-client` 直接暴露 8000。新增 `services/sso_idp` 独立 FastAPI 服务（8007，固定账户 `user01` / `admin`，口令 `666666`，`groups` claim 给管理端映射），discovery / authorize / token / jwks，授权码一次性 + PKCE S256 + RS256 ID Token；`scripts/install_sso_idp_provider.py` 幂等写 provider 与映射 | 已完成 |
| V4.39 | 管理端外观偏好改为下拉即保存 | `services/admin_ui/src/routes/preferences/+page.svelte`：去掉「保存变更」按钮与 `onSubmit`；`<select>` 的 `onchange` 直接写 dataset 预览 + `PUT /admin/api/preferences`，同一时刻只发一个 PUT（在途改动记 `pending`，回来后接着存最新一份），队列清空才弹 `toast.saved`，失败用 `formFailure` 报错并回滚到最近落库值；不再 `goto(..., invalidateAll: true)` 整页重刷，移除 `trackFormDirty` 草稿追踪；`i18n.ts` 改 `preferences.previewHint` 文案并新增 `preferences.saving`；后端、权限、CSS 不变，无迁移 | 已完成 |
| V4.40 | 管理端外壳：侧栏与内容独立滚动 | `services/admin_ui/src/routes/+layout.svelte`：非 `bare` 分支外壳 `flex min-h-screen` → `flex h-screen overflow-hidden`，右侧列加 `min-h-0`，`<main>` `flex-1 p-6` → `min-h-0 flex-1 overflow-y-auto overscroll-contain p-6`（内容区成为唯一纵向滚动容器，Topbar 在其外所以常驻）；`services/admin_ui/src/lib/components/Sidebar.svelte`：`<aside>` 加 `overflow-y-auto overscroll-contain`。登录页（`bare` 分支）不动；主题令牌、fixed 的 toast/确认框/未保存徽标、画布页固定 620px 高度都不受影响 | 已完成 |
| V4.41 | 内置 admin 角色补 casbin 角色管理权限 | `app/core/admin_authz.py::DEFAULT_POLICIES` 给 `role:admin` 加 `casbin.role_read` + `casbin.role_manage`（`registry` 里 `access` 页的 `role_list` / `permission_tree` 组件要它们，缺了 SSO 的 admin 保存角色权限 `PUT /admin/api/access/roles/*` 被 `can_show_component` 判 404）；迁移 `alembic/versions/0033_admin_role_casbin_permissions.py` 给存量库幂等补写这两条并 `authz_policy_version + 1`；`api_access_roles_write.py` 里 `role:admin` 的必须保留集合加上 `casbin.role_manage`（防自锁）；新增 `tests/test_admin_role_manage_access.py`，`test_migrations.py` 的 `HEAD_REVISION` / 版本递增断言随之更新 |

## 已移除、已替换或明确不做

| 项目 | 当前口径 | 原因 |
| --- | --- | --- |
| V1 自研线性控制流 | 由 LangGraph 图执行替换 | 条件边、并行与审批需要稳定的图语义 |
| 多实例下以 `hub.flush()` 作为续传正确性前提 | Redis 模式以 Stream 为同步回放源 | 不能要求事件恰好在另一实例的本地缓冲里 |
| 用特殊 `agentCode` 表示审批节点 | 使用显式 `type=approval` | 审批不是 Agent，定义必须自解释 |
| MCP 旧 HTTP+SSE 双端点传输 | 只支持 stdio 与 Streamable HTTP | 上游旧传输已废弃，维护两套会话语义没有收益 |
| isolated 只有骨架、运行时缺失后退回 fast | 独立容器执行；能力不足明确失败 | 静默降级会让调用方误以为获得了强隔离 |
| 只依赖容器 `State.OOMKilled` 判断沙箱 OOM | 子进程 OOM 结合 cgroup v1/v2 `oom_kill` 计数 | runner 存活时容器本身可能没有 OOMKilled |
| 在 gRPC 进程中保留默认 fork 支持 | 启动前关闭 fork 支持，并使用 tini | 避免 atfork 状态污染与孤儿/僵尸 |
| 任意镜像 ref、宿主挂载、sandbox 出网 | 镜像目录白名单、只读 payload、无网络 | 固定模板才能控制信任边界 |
| 只用静态 MCP header | 支持 OAuth client credentials、refresh、撤销与密文缓存 | 机器身份可自动续期，短期明文令牌不再进入配置 |
| 运行时默认 seccomp | dispatcher 加载项目自定义 profile | 固定 syscall 拒绝面，缺失时 fail-closed |
| 各 studio 实例各自限流 | 共享 dispatcher 租约跨 studio 生效 | 多实例不能各自按上限计费后共同超额 |
| 只记录 sandbox 耗时 | 采集 cgroup CPU、内存峰值并估算成本 | 成本需要真实资源来源，而不只是墙钟时间 |
| `backup_label` 判断物理备份 | 使用 `.webagent-basebackup` 标记 | 现代 `pg_basebackup` 产物不保证保留该文件 |
| 每个 Agent 只能使用一个模型接口 | 使用数据库 `llm_endpoint` 优先级链 | 主接口失败时自动切换，同时保留旧 Agent 字段兼容升级 |
| Skill 只能通过 API 或脚本维护 | 后台覆盖 CRUD、ZIP、资源、修订和 Agent 绑定 | 配置即数据需要与可操作的管理界面配套 |
| MCP 连接只靠进程退出释放 | 应用生命周期内周期回收空闲连接 | 避免 stdio 子进程和远端会话长期驻留 |
| checkpoint 只依赖 run 正常收尾删除 | 启动与周期巡检清理终态、过期无主 thread | 进程崩溃和删除失败需要兜底 |
| 工具参数和结果只保存在事件摘要与 `run_step.output_json` | 每次执行独立写入 `tool_call_audit` | 事件与节点输出都不是工具级审计账本，缺少稳定关联、脱敏结果和保留策略 |
| 所有管理操作共用一个环境管理员 Key | 环境 Key 负责引导，日常使用数据库管理员与角色 | 需要可撤销、可轮换、可归属到具体操作人的身份 |
| Skill 删除即抹掉内容 | 归档并保留资源与修订，恢复后先进入草稿 | 线上行为不能因历史清理静默改变，误删也必须可恢复 |
| Skill 二进制资源只能记录摘要 | 修订资源独立保存原始字节，可逐字节回滚 | “可回滚”必须覆盖真实内容，而不只是证明内容曾存在 |
| 单审批人一次点击决定流程 | 会签、去重投票、截止时间和 fail-closed 超时策略 | 多人审批需要原子计数，超时必须可预测 |
| gRPC 取消只停在 studio | 取消传播到 dispatcher，并强删一次性容器 | 调用方放弃后不能继续占用宿主资源 |
| MCP 只发现 tools | 支持 resources、resource templates、资源读取、prompts 与目录变更通知 | MCP 服务的能力不应被客户端截断 |
| 镜像签名验证 | 明确不做；继续使用镜像目录白名单、最小基础镜像和生产 digest 固定 | 用户明确不需要签名体系，避免再把它列为 TODO |
| 客户端提交 `user_id` 决定会话归属 | 会话只绑定服务端 session 派生的不可变 `app_user.id`，无匿名降级；越权统一 404 | 可伪造身份会直接破坏历史隔离与审批边界 |
| 浏览器保存 OAuth access/refresh token | 登录只建立 HttpOnly 服务端会话，第三方 token 默认不落库、不下发浏览器 | 降低 XSS 泄漏面，并让会话可以服务端立即撤销 |
| 所有管理员只走 OAuth，或所有管理员都使用本地密码 | OAuth 管理员使用 Casbin；另设独立 `super_admin_account` 提供内置及后续平台超级管理员 | 同时满足常规 OAuth 管理与平台级应急管理 |
| 手工写死管理员 role | 使用 Casbin `p/g`、permission metadata 和 OAuth 角色映射 | 权限可审计、可组合，外部目录是人员角色的权威来源 |
| 后端只提供固定管理页面 | 页面/组件注册表与 permission binding 不变，渲染层从 Ludic SSR 逐步换成 SvelteKit 组件 | 在不允许任意代码的前提下支持页面和组件级 UI 授权；渲染层可以换，授权判定不换 |
| 前端自行判定权限 | 越权判定只在 Python 侧；前端只消费「可见页面/组件」用于渲染 | 权限判定出现第二份实现必然漂移，且漂移方向通常是放行 |
| 后台和客户端共用同一 Web 进程 | `/admin` 独立 admin-web 容器，客户端不注册管理页面；共享数据库和领域语义 | 隔离发布、Session、静态资源、依赖和运行故障 |
| 用户名密码管理员登录 | 明确不做；OAuth 是唯一人员登录协议 | 不维护另一套密码、重置、锁定和高危本地账户体系 |
| 完整 OpenTelemetry SDK | 明确不做；只保留 W3C `traceparent` 传播（`app/core/trace.py`） | 排障只需要贯穿 HTTP、工具、studio、dispatcher 的链路 id，不做指标、采样与导出 |
| Ludic SSR 页面、`views/`、`/admin/static` 与手写 DOM 脚本 `admin-ui.js` | 已删除（V4.10 收尾）：页面由 `services/admin_ui`（SvelteKit）渲染，客户端验证台迁到 `services/client_ui`；Python 只保留 JSON API、认证动作与 SSE | 渲染层换成组件化前端；鉴权、CSRF、Casbin 与审计仍只在 Python 侧，见 [V4.10](../../app/design/v4.10-sveltekit-admin-ui.md) |
| admin-ui 独立 Node 服务（`adapter-node` 网关，`ORIGIN` / `ADMIN_API_BASE_URL` / `ADMIN_ALLOWED_ORIGINS`） | 已删除（V4.12）：admin-ui 改为 SSG 静态站点，由 admin-web 在 `/admin` 下同源托管，浏览器直连 `/admin/api/*` | 少一个容器/端口与一层网关；前端不再复制校验，见 [V4.12](../../app/design/v4.12-admin-ui-ssg.md) |
| 多租户数据隔离与租户级权限覆盖（`tenant_id` 列、`binding_scope`、Casbin 租户域 `tenant:*`、`?tenantId=`、`X-Tenant-ID`、`cross_tenant.read/manage`） | 已删除（V4.24 / 迁移 `0031_drop_tenant`）：平台为单租户，权限收敛为全局；预检脚本 `scripts/tenant_preflight.py` 保留为迁移安全网 | 管理端从未真正多租户，隐式分区让权限判定与审计复杂化 |
| 内置角色 `tenant_admin` | 已改名为 `admin`（V4.24），迁移同步改 Casbin 规则与 `oauth_role_mapping.role_code` | 不再有租户域，角色名去掉 tenant 前缀 |

## 发布说明：单租户收敛（V4.24）

平台自本版本起为单租户：所有用户可见全部 Agent / 工作流 / 技能 / MCP 服务器；
管理端不再接受 `?tenantId=` / `X-Tenant-ID`；内置角色 `tenant_admin` 更名为 `admin`；
迁移 `0031_drop_tenant` 不可逆，上线前需在生产库副本演练。

上线顺序（硬约束）：① 先停写入/备份并跑 `python scripts/tenant_preflight.py` 确认无非 `default` 租户数据（发现即中止，不做合并）；② 执行 `alembic upgrade head`（应用 `0031_drop_tenant`）；③ 再发布新版管理端与客户端。顺序颠倒会让旧列位行触发 Casbin `RuntimeError("invalid policy size")`。

旧版管理端/客户端不能再连新库；降级只保证结构回退，数据不可恢复。

## 阅读路径

- 查当前功能和启动方式：先读 [app/README.md](../../app/README.md)，再按需进入版本页。
- 查某项能力为什么这样设计：从下表的“设计文档”进入。
- 准备继续开发：先读 [TODO.md](TODO.md)，不要从历史 implementation plan 继续勾选。
- 修改 gRPC 契约：只改 `proto/` 契约源，再同步 V4 调用侧与 studio 服务侧的设计片段。

## 按任务定位

| 任务 | 设计文档 |
| --- | --- |
| 数据库、SSE、基础 run 生命周期 | [V1](../../app/design/v1-foundation.md) |
| Redis 多实例、租约、LangGraph | [V2](../../app/design/v2-multi-instance.md) |
| DAG、审批、工具、敏感过滤 | [V3](../../app/design/v3-orchestration.md) |
| MCP、Skill、脚本执行调用侧 | [V4](../../app/design/v4-tools-skills.md) |
| Skill 管理后台、运行期资源回收 | [V4.2](../../app/design/v4.2-admin-maintenance.md) |
| 工具审计、结果回看、脱敏与保留期 | [V4.3](../../app/design/v4.3-tool-audit.md) |
| 管理员、角色、会签、MCP 资源、运行期治理 | [V4.4](../../app/design/v4.4-governance-runtime.md) |
| 备份恢复、seccomp、共享配额、成本与 MCP OAuth | [V4.5](../../app/design/v4.5-recovery-governance.md) |
| 用户登录、Cookie 会话和历史按用户隔离 | [V4.6](../../app/design/v4.6-user-oauth-conversation.md) |
| 独立 admin-web、OAuth 管理员、账号密码超级管理员、Casbin 与 Ludic SSR | [V4.7](../../app/design/v4.7-oauth-admin.md) |
| 工作流可视化编排画布、实时校验与布局 | [V4.8](../../app/design/v4.8-workflow-visual-editor.md) |
| 配置 Agent 的 JSON 输出、结构要求或排查输出解析失败 | [V4.9](../../app/design/v4.9-agent-json-response.md) |
| 迁移后台前端、管理面 JSON API 或后台主题与 i18n | [V4.10](../../app/design/v4.10-sveltekit-admin-ui.md) |
| admin-ui 的 SSG 构建、静态分发规则与「校验归后端」 | [V4.12](../../app/design/v4.12-admin-ui-ssg.md) |
| Agent 的时间感知、上下文裁剪、工具轮次收尾 | [V4.13](../../app/design/v4.13-agent-runtime-context.md) |
| 智能体绑定编排工作流、按智能体开会话，或后台页面权限树 | [V4.14](../../app/design/v4.14-agent-workflow-and-permission-tree.md) |
| Agent 节点级覆盖、渐进技能、会话滚动摘要 | [V4.15](../../app/design/v4.15-agent-runtime-composition.md) |
| 新建 Agent 流时选择常用模板 | [V4.16](../../app/design/v4.16-agent-workflow-templates.md) |
| JSON Schema 校验失败、或下游模板引用上游 JSON 字段 | [V4.17](../../app/design/v4.17-json-schema-and-upstream-fields.md) |
| 让智能体在 studio 沙箱里跑代码（`run_code` / `skill_exec`）、工具配置页的 studio 分组 | [V4.23](../../app/design/v4.23-studio-code-tools.md) |
| 上传标准 Skill 包（zip）、导入预览 / 覆盖、技能资源管理或技能配置表单 | [V4.25](../../app/design/v4.25-skill-package-import.md) |
| 执行技能里的 CLI（多文件 helper / assets、shebang 入口） | [V4.26](../../app/design/v4.26-skill-cli.md) |
| 核对 / 修改 Agent Skills 规范一致性（frontmatter 校验、name、allowed-tools、目录包导出、激活结果） | [V4.27](../../app/design/v4.27-agent-skills-spec.md) |
| 新增 / 修改短篇小说工作流、它的审批确认闸门或排版技能 | [V4.29](../../app/design/v4.29-short-story-workflow.md)，审校回环 / 定稿清理见 [V4.37](../../app/design/v4.37-short-story-review-loop.md) |
| 修改 / 排查工具停用开关（`tool_setting`）的权限或运行期停用兜底 | [V4.30](../../app/design/v4.30-tool-setting-client-readonly.md) |
| 配置客户端模拟 SSO 登录（固定账号 `user01` / `666666`），或修未登录首屏的「后端不可用」误报 | [V4.31](../../app/design/v4.31-mock-sso.md) |
| 排查「上游输入里明明有、模型却说没有」的上下文裁剪问题，或修改 `_trim_to_budget` | [V4.32](../../app/design/v4.32-trim-keeps-current-input.md) |
| 新增 / 修改用户交互节点（interact）、审批驳回打回（rejectTarget）、调度智能体（dispatcher）、环回上限 maxLoops 或 `run_user_input` 表 | [V4.33](../../app/design/v4.33-interact-dispatch-reject-loop.md) |
| 新增 / 修改并行节点（parallel）、汇聚只跑一次（defer）、条件环或 `visits.<节点id>` 循环计数 | [V4.34](../../app/design/v4.34-parallel-node-and-conditional-loop.md) |
| 配置调度节点（dispatcher）的候选下一步，或调整调度指令里的候选说明 | [V4.35](../../app/design/v4.35-dispatcher-candidate-picker.md) |
| 挑选 / 新增内置工作流模板（辩论、翻译校对、会议纪要、审批打回、工单分拣） | [V4.36](../../app/design/v4.36-more-workflow-templates.md) |
| 调整短篇小说「审校不通过打回重写」的回环、定稿提示词或 `short_story` 安装脚本 | [V4.37](../../app/design/v4.37-short-story-review-loop.md) |
| 改管理端的确认框、成功提示、离开确认、撤销 toast 或权限页草稿 | [admin-ui README「安全网」](../../services/admin_ui/README.md)，结构守卫在 `tests/test_admin_ui_safety_guards.py` |
| studio 协议、隔离、资源限制 | [studio V4](../../services/studio/design/v4-current.md) |
| 改造 client-ui 的 SSG 静态分发、删网关配置，或接入 / 排查测试用 SSO IdP（`user01` / `admin`，口令 `666666`） | [V4.38](../../app/design/v4.38-client-ui-ssg-and-sso-idp.md) |
| 改管理端「外观偏好」页的自动保存（去掉保存按钮后的串行 PUT、在途合并与失败回滚） | [V4.39](../../app/design/v4.39-preferences-autosave.md) |
| 改管理端外壳的滚动（侧栏独立滚动、内容区滚动、顶栏常驻）或排查「整页一起滚」 | [V4.40](../../app/design/v4.40-independent-shell-scroll.md) |
| 排查 SSO 的 `admin` 在「权限管理」保存失败（404 not_found）、改内置角色默认权限 `DEFAULT_POLICIES` | [V4.41](../../app/design/v4.41-admin-role-casbin-permissions.md) |
| 下一步开发 | [TODO](TODO.md) |

## 维护规则

1. 新能力先判断属于现有版本修正，还是需要新版本。新版本新增独立文件，不改写旧版本已经发生的事实。
2. 被替换或取消的方案写进本页“已移除、已替换或明确不做”，同时说明替代方案。
3. 未完成事项只写进 [TODO.md](TODO.md)。版本设计正文可以解释限制，但不要维护第二份待办清单。
4. 完成后从 TODO 删除，并把实施结论写回对应版本页或当前说明。
5. 历史计划目录只保留过程记录；若与当前设计冲突，以本页、版本页、proto 和测试为准。
