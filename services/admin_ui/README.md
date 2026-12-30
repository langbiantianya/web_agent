# admin_ui —— SvelteKit 管理端（SvelteKit SSG，V4.12）

后台前端：**SvelteKit 3 + Svelte 5（runes）+ TypeScript + Tailwind 4**。
构建产物是一份**纯静态站点**（SSG），由 `services/admin_web` 在 `/admin` 下
同源分发——**没有独立的 Node 服务、没有第二个容器或端口**。

## 工具链

从 2026-12 起以 `npx sv@latest create`（sv 1.12.1）生成的最新模板为基准对齐（实际锁定版本见 `package-lock.json`）：
`@sveltejs/kit` 3.6、`svelte` 5.63（runes）、`vite` 8.4、`@sveltejs/vite-plugin-svelte` 7.4、
`@sveltejs/adapter-static` 4.0、`svelte-check` 4.8、`vitest` 5.1、`tailwindcss` / `@tailwindcss/vite` 4.3、
`typescript` 6.0。`package.json` 用 `^` 范围声明；升级用 `npm update`，完了跑下面的「校验与测试」。

- 模板仍在 TypeScript 6，**不要单独升到 TS 7**；
- Svelte 5.63 起 `class:` 指令已废弃，统一写成 `class={[...基础类, { active: 条件 }]}`（见 `Field.svelte` / `Sidebar.svelte` / `Toolbar.svelte`）。

## 它负责什么

只负责**渲染与交互**：页面布局、表单、列表、主题与语言。

## 它不负责什么（校验全部在后端）

**鉴权、授权与所有业务校验都只有 Python 那一侧**（`services/admin_web`）：

- 会话 Cookie 的签发与校验；CSRF 三方校验（Cookie + 头 + Session 摘要）；
- Casbin 页面/组件级权限判定；审计写入、通知发送、超级管理员口令轮换；
- 字段校验、跨表引用检查、JSON Schema 与工作流图定义校验、数值范围、
  模型配置探测。

浏览器**直接同源调用** `/admin/api/*`（`src/lib/api.ts`）：

- 会话 Cookie 是 HttpOnly，浏览器自动携带，JS 读不到；
- CSRF 令牌来自 `GET /admin/api/session`，只保存在内存里（`setCsrfToken` /
  `getCsrfToken`），写请求放进 `X-CSRF-Token` 头；刷新页面后由根布局重新装载
  会话再拿一次；
- 同源校验由 Python 做（`AUTH_ALLOWED_ORIGINS` 白名单，未配置时按请求自身的
  `scheme://Host` 比对）。SSG 之后浏览器与 API 同源同端口，**没有中间网关**，
  所以不再有 `ORIGIN` / `ADMIN_ALLOWED_ORIGINS` / `ADMIN_API_BASE_URL`
  这类网关配置。

表单把**原始输入**交给后端（例如 Agent 的 `responseSchema` 文本、Skill 的
`allowedTools` 文本、LLM 的 `priority` 字符串），后端解析校验后返回
`fieldErrors` / `message`，前端只负责把错误显示回对应字段（`src/lib/load.ts`
的 `formFailure()`）。前端**不复制**后端的校验规则。

## SSG 是怎么搭的

- `vite.config.ts`：`adapter-static` 输出到 `build/`——
  - 预渲染 HTML 壳：`index.html`、`login.html`、`agents.html`、`access.html`、`access/mappings.html`…；
  - 带内容哈希的资源：`_app/immutable/**`；
  - 回退页 `200.html`（`fallback`）：动态路由 `/admin/workflows/{code}` 与
    未预渲染的路径都回它，由浏览器里的 SvelteKit 路由决定渲染哪一页；
  - `paths.base = '/admin'`；根布局 `ssr = false` + `prerender = true`：
    壳在构建期生成，数据在浏览器里拉取。
- CSP：SvelteKit 在预渲染页里注入 `<meta http-equiv="content-security-policy">`
  （用 hash 放行那段内联启动脚本；`style-src` 含 `'unsafe-inline'`，因为根组件的
  `#svelte-announcer` 写内联 `style=` 属性，hash 管不到属性）。`admin-web` 的安全头
  中间件看到 `text/html` 时只补 `frame-ancestors 'none'`，**不再叠加**
  `script-src 'self'`，否则会把启动脚本拦掉。
- Python 侧分发在 [`services/admin_web/routes/admin_ui.py`](../admin_web/routes/admin_ui.py)：
  `/admin/` → `index.html`，`/admin/agents` → `agents.html`；
  找不到的无扩展名路径 → `200.html`；带扩展名的资源找不到就是 404（绝不回退
  成 HTML 壳）；`/admin/api/**` 等后端前缀没命中路由时回 JSON 404；
  尾斜杠规范化（`/admin` → `/admin/`，其余 308 去掉）；目录穿越拒绝；
  `_app/immutable/**` 长缓存，其余 `no-cache`。

## 本地运行

先起 admin-web（仓库根：`conda run -n web_agent python -m uvicorn services.admin_web.app:app --port 8001`），
再：

```bash
npm install
npm run dev
```

`vite dev` 会把 `/admin/api`、`/admin/health`、`/admin/logout`、`/admin/auth`、
`/admin/super-admin`、`/admin/login/*` 代理到 `ADMIN_API_BASE_URL`
（默认 `http://127.0.0.1:8001`），所以浏览器眼里的路径与生产一致。
打开 <http://127.0.0.1:5173/admin/>。

## 生产构建与部署

`npm run build` 产出 `build/`。镜像由仓库根的 `Dockerfile.admin` 多段构建：

1. `node:24-alpine` 段：`npm ci && npm run build`；
2. `python:3.14-slim-bookworm` 段：把 `build/` 拷到 `/app/admin_static`，
   设 `ADMIN_UI_DIST_DIR=/app/admin_static`，由 admin-web 同源分发。

`deploy/docker-compose.stack.yml` 与 `deploy/docker-compose.admin.yml` 里
**只有 admin-web** 一个管理端容器，宿主端口 `8001` 直接归它；`admin-ui` 不再
是独立服务（`services/admin_ui/Dockerfile` 已删除）。

本地从源码目录直接跑 admin-web（不经镜像）时不设 `ADMIN_UI_DIST_DIR` 即可：
默认读仓库内的 `services/admin_ui/build`。目录不存在时 `/admin/**` 一律 404，
后端 API 与单测不受影响。

## 校验与测试

```bash
npm run check   # svelte-kit sync + svelte-check
npm run test    # vitest（paths / i18n / 模型配置 / 画布 DOM 契约 / 权限树 / 权限页草稿 / toast / 确认框 / 脏状态 / 未保存徽标接线）
npm run build   # 生产构建（SSG）
```

后端契约（页面路由回去的是静态壳而不是渲染结果、静态分发规则、路由表快照）
在 `tests/test_admin_static_ui.py`、`tests/test_admin_complete.py`、
`tests/test_admin_canvas_island.py`、`tests/test_admin_snapshots.py`。

## 目录

```
src/
├── app.html / app.css / app.d.ts   # 外壳模板、Tailwind 4 主题令牌、全局类型
├── lib/
│   ├── api.ts                 # 浏览器直连 /admin/api/* 的客户端（CSRF 头、错误形状）
│   ├── load.ts                # 页面加载/表单失败 → 错误页 / 登录跳转 / 字段错误
│   ├── i18n.ts                # 双语词典（构建期固定，不做运行时 DOM 翻译）
│   ├── paths.ts               # /admin 前缀与 appPath / pythonPath
│   ├── types.ts               # 与 /admin/api/* 对齐的类型
│   ├── llm-presets.ts         # LLM 服务商预设
│   ├── llm-models.ts          # 默认模型选项（获取到的模型列表 + 当前值，纯函数）
│   ├── access-tree.ts         # 权限树三态与联动（纯函数，vitest 直接钉住）
│   ├── workflow-editor.css    # 画布样式
│   └── components/            # 壳层与通用组件（Sidebar / Topbar / Panel / Field / SelectField / MultiSelect / HelpTip / LlmModelField / AccessTree / TriCheckbox …）
├── routes/
│   ├── +layout.ts             # 读 locale Cookie、装载会话、写 CSRF 内存令牌
│   ├── +layout.svelte         # 壳层（侧栏 + 顶栏）；登录页 bare 布局
│   ├── +error.svelte          # 全局错误页
│   ├── +page.ts / +page.svelte               # 概览
│   ├── login/                                # 登录页（OAuth / 超管密码 / 忘记密码）
│   ├── agents/                               # 资源页：列表 + AgentForm.svelte（新建/编辑共用，V4.22）
│   ├── tools/                                # 工具配置页（V4.22）：工具目录 + 智能体可用开关
│   ├── skills/ mcp/ llm/ workflows/          # 资源页（各自 +page.ts 拉数据）
│   ├── workflows/[code]/                     # 画布页（DOM 由 workflow-editor.js 渲染）
│   └── access/ (roles + mappings), platform-admins/, preferences/, audit/
└── static/
    ├── workflow-editor-core.js  # 画布纯逻辑（无 DOM 依赖）
    └── workflow-editor.js       # 画布 DOM/SVG 渲染与交互（校验/保存直调 /admin/api）
```

## 模型配置：默认模型、服务商预设与探测

`/admin/llm` 页（菜单与标题叫「模型配置」）管 OpenAI 兼容的模型配置：接口
地址、默认模型、API Key 与优先级。

- **服务商预设**（`src/lib/llm-presets.ts`）：DeepSeek、阿里百炼。选中只预填
  `code` / `name` / `baseUrl`——**不填 Key 与模型**，避免把「预设」写成「凭据」。
- **默认模型**（`src/lib/components/LlmModelField.svelte`）：
  - 还没拿到模型列表时是文本输入（可手填模型名），带 `datalist` 候选；
  - 点「获取模型列表」拿到列表后换成下拉选择：默认选中已填的模型，没填过就
    落到列表第一个；手填过的模型名不在列表里时保留成「当前」选项，不会被冲掉；
  - 列表里没有想要的模型就点「手动输入」切回文本输入，随时可以「从列表选择」切回来；
  - 选项合并与默认取值的纯逻辑在 `src/lib/llm-models.ts`（`tests/llm-models.test.ts` 守门）。
- **探测**（浏览器 `POST /admin/api/llm/probe`）：
  - `mode: "models"` 拉取模型列表；
  - `mode: "test"` 测试连接。上游返回 402 / 429 时先探一次模型列表确认 Key
    与地址可用，再以 `limited` 标记返回（「能连上，只是当前额度受限」）。
  - 新建与编辑两份表单各自保存探测结果，互不串台。
  - 编辑态 Key 留空 = 沿用库里已存的密钥（由 Python 解密），不回显也不回传。
  - 失败只回稳定的 `errorCode`（`http_401` / `network` / `timeout` …），
    页面用 `lib/i18n.ts` 的 `probeErrorText()` 本地化，不把上游正文直接吐给用户。
  - 审计只记 `llm.probe`，不写 Key、不写上游响应正文。

## 智能体表单与工具配置（V4.22）

`/admin/agents` 的新建与编辑共用 `src/routes/agents/AgentForm.svelte`，旧页面里两套
内联表单 + 「高级设置」折叠的做法已去掉：

- **六节布局**：基本信息 / 系统提示词 / 模型与参数 / 能力绑定 / 输出 / 运行状态；
  新建与编辑结构一致，字段全部可见。
- **`?` 悬浮说明**（`src/lib/components/HelpTip.svelte`）：每个输入标题旁一个圆形 `?`，
  指针悬浮或键盘聚焦时弹出「字段说明 + 填写示例」；纯 CSS（`group-hover/help` /
  `group-focus-within/help`）实现，说明与示例都在 `i18n.ts` 的 `agents.help.*` /
  `agents.example.*` 里（中英成对）。
- **下拉多选**（`src/lib/components/MultiSelect.svelte`）：工具与技能不再是原生
  `<select multiple>`，而是「已选 chips + 带搜索的下拉面板」；候选项只来自已有配置
  （`options.skills` / `options.tools`），按分组展示、不可选的置灰并标原因
  （技能未启用/草稿、工具被停用、所属 MCP 服务器停用），底部带跳转到对应管理页的链接。
  选中值写进同名隐藏 input，提交协议不变（页面里照旧 `fieldList(fd, name)`）。
- **下拉单选**（`src/lib/components/SelectField.svelte`）：模型配置 / 技能加载方式 /
  编排工作流 / 输出格式四个下拉共用同一形状（标题 + `?` + 原生 `select` + 错误）。

`/admin/tools`「工具配置」页决定哪些工具**对智能体可见**：

- 数据来自 `GET /admin/api/tools`（`types.ts` 的 `ToolCatalogItem`），按「内置工具 /
  Studio 代码执行 / MCP 工具」三块展示：名字、描述、参数 Schema（`<details>` 折叠）、
  来源、引用它的智能体、是否对智能体开放；
- **技能页**（`src/routes/skills/`，V4.25）：`+page.svelte` 管列表 / 编辑 /
  资源 / 提交，`SkillForm.svelte` 是新建与编辑共用的五节表单（每字段带「?」说明
  与示例），`SkillImport.svelte` 走「选 zip → 解析并预览 → 导入」两步（撞码时要
  显式勾选覆盖；预览只解析不落库，显示包内资源清单与 `skill_risk` 的风险提示）。
  编辑区下半部分是资源管理：列表 + 「路径 + 文件」上传（同路径即覆盖）+ 删除；
  删除 / 归档走 `askConfirm`，有未保存草稿时的行内操作先确认丢弃。
- **Studio 代码执行**分组（V4.23）是 `source: 'studio'` 的工具（`skill_exec` 跑技能包
  脚本、`run_code` 跑模型现场写的代码）。它们**始终列出**，但 `available: false` 时整组
  上方给一条红色横幅、启用按钮置灰（`studio 未就绪`）——与后端「studio 没配就不注册」
  的口径一致；智能体表单里同款分组、不可用项置灰并带「Studio 未就绪」徽标；
- 切换开关走 `POST /admin/api/tools/{name}/toggle`（`api.ts` 的 `toggleTool`），
  成功后 `invalidateAll()` 重新拉目录；后端 409（仍被引用 / 来源不可用）的文案显示在
  页面顶部横幅；
- 工具本身不在这里定义（内置与 studio 类工具在 `app/core/tools.py`，MCP 工具在
  「MCP 服务器」页刷新出的快照里），页面只改 `tool_setting` 里的开关——没有行 =
  默认启用；「共 N 个工具，其中 M 个对智能体开放」只统计**可用且启用**的工具。

## 安全网

- **破坏性操作先确认**：删除 / 归档 / 重置等操作必须
  `await askConfirm({ title, description, confirmLabel, danger: true })`
  （`src/lib/confirm.svelte.ts`）：先确认再 `run` / 发请求，取消不执行、不转 busy；
  禁止原生 `confirm(`。确认文案写清**资源名 + 后果**。
- **提交反馈**：提交按钮用
  `<Button variant="primary" type="submit" busy={busy} busyLabel="保存中…">`
  （`src/lib/components/Button.svelte`：`variant` 为 primary / secondary / danger，
  `busy` / `disabled` 控制状态，默认 `type="button"` 防误提交）；成功分支
  `pushToast({ kind: 'success', message: t(locale, 'toast.saved' | 'toast.created' | 'toast.deleted' | 'toast.toggled') })`
  并 `setDirty(false)`（`src/lib/toast.svelte.ts`；`ToastHost` 挂在根布局，toast 自动
  消失，`timeout: 0` 常驻、可带 `action`）。
- **错误文案「机器码 + 前端词典」**：管理面 `ApiError` 响应形状为
  `{code, detail, fieldErrors}`——`code` 与 `fieldErrors` 的值都是稳定机器码，
  文案由 `errorText(locale, code)`（`src/lib/i18n.ts` 的 `err.*` 词典）按当前
  语言渲染；`detail` 只承载无法枚举的服务端兜底说明（动态资源名等），词典命中时
  不参与渲染。表单错误统一走 `formFailure(cause, locale)`：有字段级错误时横幅给
  通用「请检查下方字段」提示、具体码落字段，避免同一段文案重复出现两次。
  新增后端错误码/字段码时在 `API_ERROR_KEYS` 与 `err.*` 键组同步登记
  （`tests/i18n.test.ts` 有逐码双语渲染断言）。
- **脏状态守卫**：根布局挂 `<DirtyGuard />`；录入表单用 `bind:this` + `$effect`
  里 `trackFormDirty(form)`（清理时 `stop()` + `setDirty(false)`）；画布用
  `setDirtyProbe(() => …state.dirty)`，底部保存小表单（名称/描述/启停）的改动
  也监听回写 `state.dirty`，脏判定保持单一来源；LLM 页探测自动填入的默认模型
  在赋值处补 `setDirty(true)`；列表页有未保存草稿时执行行内启停/删除等会清空
  草稿的操作，先 `askConfirm`「丢弃未保存的编辑？」；离开有未保存修改的页面时
  弹确认（`beforeunload` 走原生确认）。画布的 `state.dirty` 是普通字段无响应性，
  页面把它包成访问器、翻转时调 `notifyDirtyChange()`（`dirty.svelte`），让派生订阅者重算。
- **未保存徽标**：根布局挂 `<UnsavedBadge />`（`src/lib/components/UnsavedBadge.svelte`），
  脏状态可见——`$derived(isDirty())` 为真时右下角浮出「有未保存的修改」小胶囊，
  保存成功 / 放弃离开（`clearDirty`）后自动消失。接线由
  [`tests/unsaved-badge.test.ts`](tests/unsaved-badge.test.ts) 源码契约钉住。
- **结构守卫**：[`tests/test_admin_ui_safety_guards.py`](../../tests/test_admin_ui_safety_guards.py)
  在 pytest 里钉住这些约定——有破坏性操作（表单 `?/delete`、`?/archive`、
  `?/reset`、`?/remove`、`?/revoke`，单双引号都识别；或 `deleteXxx(`、
  `archiveXxx(` 一类调用与 `removeRole`）的页面必须含 `askConfirm(`，且带破坏性
  `action` 表单的页面必须有 `onSubmit` 拦截（不许纯静态提交）；有数据录入写表单的
  页面必须含 `trackFormDirty(`（只有 `?/toggle` 等即时动作表单的页面，如 tools，除外）；
  不允许原生 `confirm(`；根布局必须挂
  ToastHost / ConfirmHost / DirtyGuard 三个宿主。新增这类页面时若失败，按提示
  接入即可。

## 删除后能撤销

Agent、模型配置、MCP 服务器、工作流与平台超级管理员的删除是**硬删除**，但
删除前会留快照：删除响应仍带回 `undoId`，撤销端点仍是
`POST /admin/api/undo/{entry_id}`（按**资源类型**判定写权限——撤销一个模型配置
不该要求 Agent 编辑权）。前端不再跳 `?undo=<id>` 显示撤销条，而是弹出**常驻成功
toast**（`timeout: 0`），点「撤销删除」按钮后调用 `undoDelete(undoId)` 并
`invalidateAll()` 刷新列表。撤销失败会关闭原 toast，并弹出错误 toast（「操作失败」）。

## 相关文档

- [V4.10：后台前端迁移到 SvelteKit](../../app/design/v4.10-sveltekit-admin-ui.md)（页面迁入 SvelteKit、管理面 JSON API 契约）
- [V4.12：admin-ui 改为 SSG，由 admin-web 同源托管](../../app/design/v4.12-admin-ui-ssg.md)（静态站点、后端校验归位）
- [V4.14：智能体工作流化与页面权限树](../../app/design/v4.14-agent-workflow-and-permission-tree.md)（权限树页面与智能体页的编排工作流字段）
- [V4.10 § 智能体表单与工具配置](../../app/design/v4.10-sveltekit-admin-ui.md#智能体表单与工具配置v422)（V4.22：六节表单、`?` 说明浮层、工具/技能下拉多选、`/admin/tools` 工具配置页）
- [V4.23：studio 代码执行工具与工具配置页 studio 分组](../../app/design/v4.23-studio-code-tools.md)（`run_code`、工具目录 `source=studio` 与可用性）
- [V4.25：标准技能包（zip）导入与技能配置流程](../../app/design/v4.25-skill-package-import.md)（`/admin/skills` 的上传预览、编辑表单、运行档与资源管理）
- [V4.15：Agent 运行时组合、渐进技能与长会话记忆](../../app/design/v4.15-agent-runtime-composition.md)（智能体运行时参数、工作流节点覆盖编辑框）
- [V4.16：常用 Agent 工作流模板](../../app/design/v4.16-agent-workflow-templates.md)（新建工作流的模板选择器）
- [services/admin_web/README.md](../admin_web/README.md)：API、鉴权与静态分发
- [deploy/README.md](../../deploy/README.md)：端口与反向代理