# 设计 TODO

本页只保留当前仍未交付的工作。已完成能力、替换关系和验证记录在
[设计总目录](README.md) 与 [V4.4](../../app/design/v4.4-governance-runtime.md) 中维护。

优先级：`P0` 阻断生产采用，`P1` 重要缺口，`P2` 体验与扩展。

截至 V4.11 设计，OAuth/OIDC 主链路、独立 admin-web 业务页、workflow 可视化编排器
和 Agent JSON 输出契约已经落地，旧管理员 API Key 管理栈已退役；后台前端
迁移到 SvelteKit 的阶段 A–E、部署接线与端到端联调**均已完成**；存量会话归属
已收紧为必填并配好留痕与迁移工具；客户端账号与管理账号的**权限域分离**已落地。
尚未完成的 **P1** 只剩一项：真实 IdP 联调（含登录限频、过期 attempt 清理、
provider 故障监控）；
其余均为 P2，涵盖成本账本、容器预热、MCP 能力边界与构建依赖。

## 后台前端迁移（SvelteKit）

见 [V4.10：后台前端迁移到 SvelteKit](../../app/design/v4.10-sveltekit-admin-ui.md)。
迁移分 A–E 五个阶段，**均已收尾**：登录页、业务页、错误页与工作流画布全部
由 `admin-ui` 渲染，**Python 不再渲染任何前端页面**（也不再分发页面静态
资源）。鉴权与授权**不重写**：会话 Cookie、CSRF、Casbin 判定、审计、Argon2
口令全部留在 Python 侧。

- [x] **P1：阶段 B —— 资源页迁移（五页全部完成）**
  `agents` / `skills` / `mcp` / `llm` / `workflows` 五个列表页及其表单迁到
  SvelteKit。每页至少一条 Playwright 用例（读一条 + 写一条），失败信息要能
  指到具体组件，而不是只报「页面没渲染出来」。

  **已完成**：
  - `agents`（`/admin/agents`）：Python 侧 `GET/POST /admin/api/agents`、
    `GET/PUT/DELETE /admin/api/agents/{code}`、`POST .../toggle`；SvelteKit
    页面含列表、搜索/排序/分页、创建表单与编辑面板；浏览器实测读、写、改、
    删全链路通过，JSON Schema 的「显式 null = 写 NULL」语义与页面路由一致。
  - `llm`（`/admin/llm`）：Python 侧 `GET/POST /admin/api/llm`、
    `GET/PUT/DELETE /admin/api/llm/{code}`、`POST .../toggle`；明文 Key
    不回显（只有 `hasApiKey`）；仍被 Agent 引用的连接不能停用、不能删除。

  - `skills`（`/admin/skills`）：Python 侧 `GET/POST /admin/api/skills`、
    `GET/PUT /admin/api/skills/{code}`、`POST .../archive`；更新会先写
    **修订快照**（旧正文可回滚），正文变了要重算 `content_hash`；仍被智能体
    引用时不能停用、不能归档。
  - `mcp`（`/admin/mcp`）：Python 侧 `GET/POST /admin/api/mcp`、
    `GET/PUT/DELETE /admin/api/mcp/{code}`、`POST .../toggle`、
    `POST .../refresh`；**凭据字段只写不回显**（只回显 `envKeys` /
    `headerKeys`）；stdio 不许带 URL、http 不许带命令；刷新工具目录用**另一个
    组件权限** `mcp_refresh`。
  - `workflows`（`/admin/workflows`）：Python 侧 `GET/POST
    /admin/api/workflows`、`GET/PUT /admin/api/workflows/{code}`、
    `POST .../toggle`、`DELETE .../{code}`。**图定义只有画布这一条写路径**——
    PUT 只改名称与描述，传入的 `definition` 被忽略；画布当时仍由 Python 渲染，
    通过「未匹配路由回退」接入（阶段 D 的落地方式）。**本轮收尾后**：画布迁入
    SvelteKit，`PUT` 接受 `definition` 整图保存，并新增 JSON 校验端点
    `POST /admin/api/workflows/validate`。

- [x] **P1：阶段 C —— 访问控制页迁移（七页全部完成）**
  `access/pages`、`access/components`、`access/roles`、`access/mappings`、
  `platform-admins`、`preferences`、`audit` 迁到 SvelteKit。
  **硬约束**：前端只消费服务端下发的「可见页面/组件」，越权判定仍然只在
  Python 侧；前端不得出现第二份权限判断逻辑。

  **已完成**：
  - `access/pages`（`/admin/access/pages`）：Python 侧
    `GET /admin/api/access/pages`、`PUT /admin/api/access/pages/{page_code}`。
    绑定是**整组替换**（先删该「页面 × 租户范围」下的旧绑定，再写新的）；
    平台超级管理员可写全局与任一租户，租户管理员只能写自己的租户（跨租户
    一律 403）；**关键页面不能被清空**，否则管理员会把自己关在门外。
  - `access/components`（`/admin/access/components`）：
    `GET /admin/api/access/components`、
    `PUT /admin/api/access/components/{page_code}/{component_code}`，语义与
    页面权限一致，只是绑定对象换成组件。
  - `access/roles`（`/admin/access/roles`）：
    `GET/POST /admin/api/access/roles`、`PUT/DELETE
    /admin/api/access/roles/{role_code}`、`PUT .../inheritance`。拒绝重复
    角色（409）、跨域继承、未知父角色与**循环继承**；被映射或子角色引用的
    角色不能删（409 `in_use`）；内置角色（viewer / operator / tenant_admin）
    受保护。
  - `access/mappings`（`/admin/access/mappings`）：
    `GET/POST /admin/api/access/mappings`、`PUT/DELETE
    /admin/api/access/mappings/{mapping_id}`。同一供应商下
    （供应商 + 声明字段 + 外部值）重复即 409；目标角色必须在该供应商租户下
    存在。
  - `platform-admins`（`/admin/platform-admins`）：
    `GET/POST /admin/api/platform-admins`、`DELETE .../{account_id}`、
    `POST .../{account_id}/reset-password`。**只有 owner 能进这个页面**——
    平台超级管理员会绕过 Casbin，所以接口里显式判 `is_owner`，非 owner
    一律 404；owner 账号本身受保护，删不掉。
  - `preferences`（`/admin/preferences`）：`GET/PUT
    /admin/api/preferences`，主题 / 色温 / 密度按管理员分别保存；取值不在
    白名单里一律 400，不静默存进去。
  - `audit`（`/admin/audit`）：`GET /admin/api/audit`，按当前租户与
    「运行 ID / 工具名 / 来源 / 结果」筛选；脏值（如 `ok=maybe`）归一成
    「不限」，不当成有效条件传下去。

  另外补上了**撤销删除**这条此前缺失的链路：删除响应带回 `undoId`，
  `POST /admin/api/undo/{entry_id}` 按**资源类型**判定写权限后原样恢复
  （撤销一个 LLM 端点不该要求 Agent 编辑权）。Agent / LLM / MCP / 工作流 /
  平台超级管理员五个页面都已接上「撤销删除」条。

  浏览器实测：七页全部渲染正常；页面权限矩阵可读可存；角色可创建、改权限、
  改继承、删除；偏好切换后 `<html data-admin-theme>` 立即生效；删除后撤销
  能把记录恢复回来。

- [x] **P1：SvelteKit 与真实 admin-web 的端到端联调**
  已与真实 admin-web 联调跑通：登录页代理、`Set-Cookie` 透传、登录态保持、
  概览页渲染、写操作的 CSRF 头、未登录 302 到登录页、旧 Ludic 页面回退，
  全部在真实浏览器里验证过。

  过程中发现并修掉一个**真实的部署级缺陷**：浏览器发的是公网 Origin，
  Python 看到的是内部地址，代理过来的写请求一律被判成跨源，登录直接失败。
  修法是**分层校验**而不是放行——SvelteKit 先校验浏览器的 Origin，不通过
  就 403；通过后把 Origin 重写成 Python 自己的 origin，Python 的同源检查
  因此照常通过。详见 [V4.10 的「Origin 的分层校验」](../../app/design/v4.10-sveltekit-admin-ui.md)。

- [x] **P1：部署接线**
  新增 `admin-ui` 容器（`services/admin_ui/Dockerfile`，node:24-alpine 两段
  构建，`PORT=3000`，`ADMIN_API_BASE_URL=http://admin-web:8001`），接管
  `/admin/*`；它再把仍属 Python 的路径（`/login`、`/auth`、`/logout`、
  `/static`）与**尚未迁完**的页面（workflow 画布、OAuth provider）转发回
  `admin-web`。对外端口归 `admin-ui`，浏览器地址不变；`admin-web` 只在
  compose 网络内可达，另留 `127.0.0.1:8011` 回环口供排查与回退。

  **已完成**：`services/admin_ui/Dockerfile`（构建段装全量依赖跑
  `vite build`，运行段只留生产依赖与产物，非 root、只读 rootfs）；
  `deploy/docker-compose.stack.yml` 与 `deploy/docker-compose.admin.yml`
  补服务定义；`deploy/README.md` 写清端口归属与回退路径。

  顺带修掉一个**只在生产拓扑下才会暴露的缺陷**：Python 的同源校验有
  白名单与 Host 两种模式，两种模式下「转发给 Python 的 Origin」改写方向
  **相反**。之前网关无条件改写成内部地址，在配了 `AUTH_ALLOWED_ORIGINS`
  的生产环境里会把**所有写请求**拒掉——登录直接失败，而本地开发（没配
  白名单）完全正常。现在新增 `GET /admin/api/origin-policy` 让网关知道
  当前模式：白名单模式原样转发浏览器 Origin，Host 模式才改写成内部地址。

- [x] **P2：阶段 D —— workflow 画布 island 化**
  现有 `workflow-editor.js`（66 KB）+ `workflow-editor-core.js`（11 KB）作为
  island 保留，只把外壳换成 SvelteKit。**本阶段不重写画布**——重写是一次
  需要独立验收的大工程，与「换前端框架」必须分开。

  **已完成**：Python 侧新增 `GET /admin/workflows/{code}/canvas`——只返回
  画布的**片段页**（画布 DOM + `workflow-editor.css` + 两份画布脚本 +
  `admin.css`，**没有**导航外壳）；SvelteKit 侧新增 `/admin/workflows/{code}`
  页面，用 `<iframe>` 承载这段片段，画布外面的标题、状态、返回链接归
  SvelteKit。画布的校验（`POST /admin/workflows/validate`）与保存
  （`POST /admin/workflows/{code}/update`）请求仍然同源，经网关转发给
  Python；保存后的落点回到片段页，画布不会跳进整页。

  用 `iframe` 而不是把片段拼进 DOM：画布脚本会遍历自己的 DOM、依赖
  `admin.css` 里那 283 个 CSS 变量，而 SvelteKit 侧是 Tailwind 令牌体系，
  iframe 给画布一个**隔离的文档**，两套样式不会互相污染。

  整页画布 `/admin/workflows/{code}` 保留着——它是**回退路径**：关掉
  `admin-ui` 容器后管理端照样能用。新增用例 `tests/test_admin_canvas_island.py`
  锁住「片段页无外壳、画布 DOM 与写路径不变、整页仍有外壳」三条。

  生产实测又暴露了三个坑，都已修掉：画布片段页必须允许**同源** iframe
  嵌入（`admin-web` 默认的 `X-Frame-Options: DENY` 会让浏览器拒绝渲染这一帧）；
  `/admin/workflows/validate` 必须显式留在 Python 独占清单里（否则被
  SvelteKit 的 `/admin/workflows/[code]` 吃掉，实时校验静默失败）；网关必须
  转发 `Accept` 头（否则 Python 返回 303 而不是 JSON，画布把成功的保存报成
  「保存失败」）。

- [x] **P2：阶段 E —— 下线 Ludic 视图层**
  删除 `services/admin_web/views/` 的页面渲染与页面路由，`admin-web`
  收敛为**纯 JSON API + 登录页 + 画布 island**。删除前打 tag；对应的
  Python 页面快照基线同步删除。删除后回退方式是按 tag 重建镜像。

  **已完成**：
  - `views/` 从 17 个模块收缩到 **3 个**：`shell`（登录页与错误页的片段）、
    `login`（登录页）、`workflow_editor`（画布 island 的片段页）；
  - `routes/` 只剩 **管理面 JSON API + `auth`（登录/登出）+ `workflow_canvas`
    （画布的三个端点）**；原来 20 个页面路由模块（`agents` / `llm` / `mcp` /
    `skills` / `access*` / `oauth_providers` / `platform_admins` /
    `preferences` / `undo` / `dashboard` / `audit` / `workflows` …）整体删除；
  - 页面路由与 API 共用的判定（`may_bind_permissions`、`available_tenants`、
    `mapping_counts` …）从页面模块搬到 `services/admin_web/access_api.py`，
    偏好白名单搬到 `services/admin_web/preference_values.py`——**判定只有一份**；
  - `admin-ui.js`（68 KB）**保留**：登录页还要用它做「账号密码登录」展开与
    语言切换；它是登录页唯一的脚本，不是死代码；（本轮收尾时随登录页迁入
    SvelteKit 一起删除）；
  - 页面快照基线从 34 份收缩到 5 份（登录页、错误页、画布片段页 × 空/非空
    数据集），**路由表快照保留**——它现在是「admin-web 暴露了哪些端点」的守卫；
    （本轮收尾时页面快照全部删除，只剩 `tests/snapshots/admin/routes.json`）；
  - 约 100 个只测旧页面的用例随页面一起删除；**行为没丢**：能迁到 API 的
    改写成 API 用例（撤销权限按资源类型判定、Agent schema 清空、画布保存
    落库与落点、实时校验的中文错误），新增 `tests/test_admin_workflow_canvas.py`
    钉住画布协议；
  - 回退 tag：`v4.10-pre-stage-e`（回退方式：按该 tag 重建镜像）。

  **验证**：Python 全量 **1106 passed / 30 skipped**（删除前是 1296 —— 少的
  是随旧页面一起退休的页面级用例）。

- [x] **P1：收尾 —— 登录页与画布迁入 SvelteKit，Python 不再渲染任何页面**
  阶段 E 之后 Python 侧还残留三样渲染物：登录页（`views/login.py`）、画布
  island 片段（`views/workflow_editor.py` + `routes/workflow_canvas.py`）与页面
  静态资源（`static/admin.css`、`admin-ui.js`、`workflow-editor.*`）。本轮把它们
  全部迁进 SvelteKit，**Python 不再返回任何 HTML**。

  **已完成**：
  - 登录页由 `services/admin_ui/src/routes/login/+page.svelte` 渲染；OAuth 起始、
    超管密码登录、忘记密码三个表单仍提交到 Python 认证动作
    （`/admin/login/oauth/*`、`/admin/login/super-admin`、
    `/admin/super-admin/forgot-password`）；新增
    `GET /admin/api/login-providers` 给登录页读取可用 OAuth 供应商；
  - 登出：`services/admin_ui/src/routes/logout/+server.ts` 在服务端带 CSRF 调
    Python `/admin/logout`，再把清理 Cookie 原样带回；
  - 画布：`/admin/workflows/{code}` 直接渲染画布 DOM（不再是 iframe）；
    `workflow-editor{,-core}.js` 与 `workflow-editor.css` 迁到 `services/admin_ui`
    的 `static/` 与 `lib/`；校验与保存走 `routes/workflows/validate` 与
    `routes/workflows/[code]/save`，在服务端带 CSRF 调 Python JSON API；
  - Python 侧删除 `views/`、`static/`、`routes/workflow_canvas.py`，忘记密码路由
    拆到 `routes/auth_password.py`；`GET /admin/api/workflows/{code}` 补上
    `definition` / `agents` / `canWrite`，`PUT` 接受 `definition` 整图保存，
    新增 `POST /admin/api/workflows/validate`；
  - 所有 Python 响应统一 `X-Frame-Options: DENY` 与 `frame-ancestors 'none'`；
  - 测试：页面快照基线删除（只留 `routes.json`），旧的 island / 页面断言换成
    「Python 不提供页面端点」与 JSON API 行为断言；
  - 回退：`admin-web` 已没有任何页面，回退只能按 tag 重建镜像。

- [x] **P1：客户端验证台迁入 SvelteKit（`services/client_ui`）**
  原 `web/index.html`（57 KB 单文件页面）整体迁到独立 SvelteKit 工程：
  `src/routes/+page.svelte`（DOM）+ `src/lib/verification.js`（原脚本）+
  `src/app.css`（原样式）；`src/hooks.server.ts` 把 `/api/*`、`/auth/*` 与 SSE 流
  在服务端反代给 Python 客户端服务。Python 的 `GET /` 页面路由删除（404），
  `Dockerfile` 不再 `COPY web/`；compose 里宿主 `8000` 端口归 `client-ui`，
  `web-client` 只在 compose 内网 `expose: 8000`。`web/` 目录整个删除。

- [ ] **P2：页面级 Playwright 覆盖补全**
  阶段 B/C 的每页一条用例目前是**手工浏览器实测**，还没有固化成 Playwright
  用例。长尾的表单项（LLM 端点探测、OAuth provider、审计筛选）需要单独的
  用例。

- [ ] **P2：管理面 API 的错误文案要改成「机器码 + 前端词典」**
  Python 侧的校验失败目前直接返回**中文文案**（如「初始 Agent 不存在或已停用」
  「存在未知权限」），SvelteKit 前端原样显示。结果是默认英文界面里中英
  混排，切换语言对错误提示无效。同一段文案还在页面顶部横幅和字段下方**重复
  出现两次**。
  修法：`ApiError` 返回稳定的错误码（如 `agent_not_enabled`、
  `unknown_permission`）与字段级码（`field_errors: {agentCode: "agent_not_enabled"}`），
  文案交给前端词典按当前语言渲染；确实无法枚举的兜底文案再留在服务端，但要走
  `detail` 字段而不是 `message`，避免和机器码混用。**这条只影响文案，不动鉴权判定。**

## 隔离执行与成本

- [ ] **P2：预启动 sandbox 容器池**
  当前启动期已检查并拉取镜像，消除首个请求的镜像拉取成本；尚未预先创建容器。
  若继续优化冷启动，需要为每个预热容器预分配 payload 挂载、设置回收租约，并验证
  长时间空闲容器的安全与内存成本。

- [ ] **P2：多 dispatcher 之间共享配额和预算**
  当前租户/技能租约在一个共享 dispatcher 内跨多个 studio 实例生效。多个独立
  dispatcher 之间尚未共享状态；拆分 dispatcher 前必须把准入状态迁到共享存储，
  否则不能宣称全局一致。`services/dispatcher/quota.py` 明确假设 dispatcher 是唯一
  共享控制面，这个假设在多 dispatcher 部署下不成立。

- [ ] **P2：累计计费账本**
  当前按真实 CPU 秒、内存峰值和启动耗时计算“活动请求成本”，用于准入和运行观测；
  尚未把每次消耗持久化为可对账的累计账单，也未接入云厂商价格目录。全仓目前没有
  billing/ledger 相关表或模块。

- [ ] **P2：token 成本统计**
  `run` 表没有 usage / token 列，模型用量只随 done 事件短暂存在，没有可对账的
  累计口径。要核算「某个工作流 / 租户花了多少 token」，需要先定用量来源（哪些端点
  返回 usage、哪些不返回）与缺口的估算口径，再谈成本换算。

## 用户身份与会话

- [ ] **P1：OAuth 生产加固与真实 IdP 联调**
  [V4.6 方案](../../app/design/v4.6-user-oauth-conversation.md) 中的 OIDC、PKCE、
  HttpOnly 服务端会话、CSRF、供应商管理和 conversation owner 隔离已经实现，
  并已通过专用 PostgreSQL 测试库验证。
  动态供应商配置（管理员配置一个或多个 provider，不写死）已在专用测试部署上对一个
  真实 OIDC IdP 完成端到端联调：admin 新建第二个 provider 后，客户端 `/api/auth/providers`
  与 admin 登录页按 `client_login_enabled` / `admin_login_enabled` 正确分流，新 provider
  的 authorization-code 登录成功；同时修复了 endpoint 字段无法清空和 `scopes: null`
  导致管理接口 500 的两个缺陷，并补充回归测试。
  上线前仍需用实际 `AUTH_DEFAULT_TENANT` 对应的 IdP 完成浏览器联调。
  三项加固中的**两项已完成**（V4.10）：
  - [x] **start/callback 限频**（已完成）：新增 `app/core/oauth_login_guard.py`，
    按「客户端 IP × 供应商」计数，两道闸：start 闸限制登录事务的拉起频率
    （超限 429），callback 闸限制失败次数（超限改用 `rate_limited` 错误码跳转）。
    分组键是**掺了 SECRET_KEY 的 IP 哈希**，库里不存明文 IP；默认**不信任**
    `X-Forwarded-For`（这个头由客户端自由填写，认它等于让攻击者自选分组键），
    需要可信反代时用 `OAUTH_TRUSTED_PROXY_HEADERS=true` 打开。
  - [x] **过期 `oauth_login_attempt` 周期清理**（已完成）：`oauth_attempt_retention_days`
    到期的事务由后台任务批量删除（`app/main.py` 生命周期内启动/停止）。这张表
    同时是限频的计数来源，不清理就会一直涨。
  - [x] **provider 故障监控**（已完成基础能力）：每次失败把**稳定错误码**写回
    那一行事务（`failure_code` / `failed_at`），后台巡检按窗口统计每个供应商的
    失败率与主因，超阈值打 WARNING，运维从日志就能看出是哪个 IdP 在坏。
    **仍缺**：管理后台里的一张 provider 健康面板（当前只有日志，没有界面）。
  - [ ] **真实 IdP 浏览器联调**（未完成）：需要用实际
    `AUTH_DEFAULT_TENANT` 对应的 IdP 走一遍 start → callback → 会话，并验证
    限频在真实反代后面的分组键是否正确（取决于 `OAUTH_TRUSTED_PROXY_HEADERS`
    与反代是否覆盖 `X-Forwarded-For`）。

- [x] **P1：存量 conversation 归属迁移（已完成）**
  归属字段已经**收紧为必填**，旧列 `conversation.user_id` 已删除，配套的显式
  映射与归档工具已就位。

  **已完成**：
  - `app/models/conversation.py`：`owner_user_id` 改为 **NOT NULL**，删掉旧的
    `user_id` 列（客户端自报字段，从未参与认证与查询）；新增
    `owner_assigned_at` / `owner_assigned_by`——写明归属是什么时候、由谁确认的；
  - `app/models/conversation_owner.py`：新增 append-only 的
    `conversation_owner_event` 表。它落在**会话自己的库**里——管理端与客户端是
    两个库，管理端的审计表记不到这里的变更，而给 admin-web 开客户端库的权限
    正是「分库分账号」要禁止的；
  - `scripts/conversation_owner_tools.py`：**盘点 / 显式映射 / 导出归档**三个
    子命令。映射只处理文件里点名的会话，**必须写不可变的 user id**——
    按 username 自动认领等于把 A 的历史送给 B（username 可改名、可复用）；
    每次改动都留痕（谁、何时、从谁改成谁、为什么）；
  - 迁移 `0022`：加列、建留痕表，并在**没有无主会话**的前提下收紧约束。
    有孤儿就**直接失败**并说明该怎么办——带着无主数据继续启动，只会把
    「归属不明」这个既成事实藏得更深；
  - 归档的语义是「导出（含消息正文）后移出在线表」：归属必填之后，在线表里
    不再存在「无主」这个状态；run 记录是运维事实，保留在线上。

  **为什么是命令行工具而不是后台页面**：会话在**客户端库**，管理端连不上它，
  也不该连（「分库分账号」）。工具跑在客户端这一侧，用运维身份执行。

  **生产实测**：客户端库当前 `conversation` 0 行、无主 0 行，迁移 `0022` 直接
  通过。将来若库中出现无主会话，按 `scripts/README.md` 的流程先映射、再归档，
  然后重跑迁移即可。

## 账号独立（V4.11）

- [x] **P1：客户端账号与管理账号各自独立**
  见 [V4.11：客户端账号与管理账号的权限域分离](../../app/design/v4.11-account-separation.md)。

  **已完成**：
  - **API 层**：`app/api/router.py` 拆成 `client_router` 与 `admin_router`。
    管理面 JSON API（Agent / Workflow / LLM / MCP / Skill / 工具审计 /
    供应商）整体从**客户端服务**迁到 admin-web，路径不变（`/api/agents` 等），
    由 `services/admin_web/api_app.py` 提供，数据库会话换成管理账号的；
    客户端服务只保留终端用户侧的路由；
  - **数据库层**：`app/core/db_separation.py` 按表划权限域。管理域表
    （`admin_*` / `super_admin_*` / `casbin_rule` / `oauth_role_mapping` /
    `authz_policy_version`）对客户端账号**零权限**；客户端域表按表授 DML，
    `oauth_provider` 只读；**收回默认权限**，防止下一次迁移新建的表自动
    回到共享状态；
  - **工具与接线**：`scripts/separate_db_accounts.py`（`--check` / `--apply`）
    与 `scripts/admin_entrypoint.py` 启动时自动分离；分库部署不做处理；
  - **回归**：`tests/test_db_separation.py` 钉住「客户端应用没有管理面路径」、
    「按表撤/授」「管理域表永不授权」「残留可读会被报出来」。

  **为什么必须动接口面**：只要管理面路由还在客户端服务里，客户端服务就得
  读后台身份表，客户端数据库账号就**必须**保留管理域表的权限——两边的账号
  绑在一起，「各自独立」就无从谈起。

## Agent 输出格式

- [ ] **P2：按 JSON Schema 校验模型输出**
  V4.9 的 JSON 输出契约只保证「是合法 JSON」：Schema 是给模型看的结构说明，
  服务端不校验实例是否真的满足 Schema。要拒绝「语法对但结构不对」的输出，
  需要引入 JSON Schema 校验依赖，并先定「不合 Schema 时是重试还是直接失败」
  —— 这条策略不定，模型可能被无休止地要求重排结构。

- [ ] **P2：上游 JSON 输出的结构化渲染**
  JSON 模式下游节点拿到的仍是上游输出的**文本**形式，渲染进下游 prompt 时不会
  自动展开成结构化字段。要让下游按字段引用上游结果，需要定义「JSON 输出在模板
  里的寻址语法」，并与 `inputTemplate` 的 `{{upstream.x}}` 机制对齐。

## MCP

- [ ] **P2：MCP authorization-code 用户委托**
  当前已完成 OAuth `client_credentials` 机器身份、refresh token、加密缓存和撤销。
  需要用户同意页与浏览器回调的 MCP 服务仍不可用，后续应接独立 OAuth 前端。

- [ ] **P2：MCP 跨实例在线状态**
  当前在线状态明确是 `online_scope=instance`，不是集群共识。若控制台要求跨实例统一展示，
  需要引入共享健康状态与过期租约。

## 审计与归档

- [ ] **P2：超大工具结果对象存储归档**
  工具审计结果默认最多保存 64K 字符。需要无限归档时，应接对象存储，并补齐签名下载、
  生命周期、访问控制和租户隔离；数据库账本继续只保存可查询摘要。

## 构建与依赖

- [ ] **P2：Python 3.15 升级（当前统一锁定 3.14）**
  **当前口径：全部镜像与本地开发环境统一锁定 Python 3.14**——主服务、admin-web、
  studio、dispatcher、sandbox 与测试镜像都是 3.14，不再混版本。这不是保守，
  是当前唯一能装上的版本：依赖链上三个「没有 cp315 轮子」的二进制包会把 3.15
  顶回源码编译，而 slim 镜像里没有 C 编译器。

  | 包 | 谁引入 | 症状 |
  | --- | --- | --- |
  | `zstandard` | `langgraph` → `langchain-core` → `langsmith` | **任何版本都没有 cp315 轮子**，只能源码编译（要 C 编译器） |
  | `orjson` | `langgraph-checkpoint-redis` / `langgraph-sdk` | 最新版最高 cp314，3.15 上退回源码编译 |
  | `PyYAML` | `alembic` → `Mako` → `PyYAML` | 最新版最高 cp314；admin-web 也被这条链卡住 |

  3.15 解释器上实测：`pip install pyyaml` 直接 `Failed to build pyyaml`；把
  `--ignore-requires-python` 开到全局更糟——pip 会挑到没有 cp315 轮子的版本再
  回退源码编译（zstandard 即如此），所以不能靠这个开关绕过。

  另外两条独立的障碍：`langsmith` 从 0.3.45 起依赖 `zstandard`，而
  `langchain-core` 1.7.0 起要求 `langsmith>=0.14.9`，绕开只能给编排引擎降依赖
  （langchain-core 降到 1.6.0 + langsmith 钉到 0.9.x），风险大于收益；
  `grpcio` 侧只有 1.85.1 提供 cp315 轮子，而它在无 AVX 的 x86_64 小主机
  （`100.114.77.27`）上有 import 即段错误（退出 139）的记录。

  **解锁条件**（四条都满足才动版本号）：
  1. `zstandard`、`orjson` 与 `PyYAML` 发布 cp315 轮子；
  2. `langgraph-checkpoint-redis` 的 `Requires-Python` 放开到 3.15；
  3. `grpcio` 1.85.1 在无 AVX 主机上的段错误被证实不复现，或上游给出可用的
     旧版 cp315 轮子；
  4. 在真实部署主机上把五个镜像全部重建并跑通 Docker e2e（当前 30 个真实容器
     用例只能在有 Docker 的环境跑）。

- [ ] **P2：把「解释器升级」写进开发环境的固定流程**
  本机之前踩过的坑：`.venv` 是用 scoop 的 `python`（指向 `current` 软链）建的，
  scoop 把 `current` 切到 3.15.2 之后，venv 里的解释器被拽着升到 3.15，而
  site-packages 里还是 3.14 ABI 的 `.pyd`，报 `DLL load failed` / `DLL 初始化例程失败`，
  根因完全看不出。当前已在 `app/README.md` 写明「用带版本号的解释器路径建 venv」，
  但还需要一条可执行的检查（例如 CI 里比对 `pyvenv.cfg` 的 `version` 与
  `sys.version`），避免同类问题再次以「依赖坏了」的形式出现。

## 已完成

- [x] **P1：Python 版本统一锁定 3.14 与 pywin32 显式钉版**
  主服务、admin-web、studio、dispatcher、sandbox 与测试镜像统一锁定 Python 3.14，
  本地开发环境同步到 3.14.7（用带版本号的解释器路径重建，避免 scoop `current`
  软链把 venv 拽到别的版本、留下 ABI 错位的 `.pyd`）。升 3.15 的前置条件写进
  上一节的「Python 3.15 升级」。同时在 `requirements.txt` 显式钉住
  `pywin32==312; sys_platform == "win32"`——它是 MCP SDK 在 Windows 上的硬依赖
  （`mcp.server.stdio` → `mcp.os.win32.utilities` → `pywintypes`），此前只靠
  `mcp` 传递引入，轮子按 CPython ABI 发布，解释器一换就只剩旧 `.pyd`。
  venv 重建方式也写进了 `app/README.md`（必须用带版本号的解释器路径）。

- [x] **P1：Workflow 编排可视化**
  手写 definition JSON 的后台编辑器已替换为拖拽画布编排器
  （`/admin/workflows/{code}`），见 [V4.8](../../app/design/v4.8-workflow-visual-editor.md)。
  图结构校验规则仍只有一份（`app/core/workflow_def.py`），后台通过
  `POST /admin/workflows/validate` 拿结构化问题，客户端 API 契约不变。
