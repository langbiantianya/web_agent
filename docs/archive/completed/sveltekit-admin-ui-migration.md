# 已完成：后台前端迁移到 SvelteKit（V4.10）

> 本文件是 [docs/design/TODO.md](../../design/TODO.md) 里**已完成**条目的归档，
> 原「后台前端迁移（SvelteKit）」一节里勾掉的条目，对应 V4.10 的 A–E 阶段与收尾。

> 保留原文只为追溯，**不是当前待办**；当前口径见 [设计总目录](../../design/README.md)。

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
  因此照常通过。详见 [V4.10 的「Origin 的分层校验」](../../../app/design/v4.10-sveltekit-admin-ui.md)。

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
