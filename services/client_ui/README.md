# client_ui —— 客户端功能验证台（SvelteKit SSG，V4.38）

客户端功能验证台的前端：原 `web/index.html` 的单文件页面迁到这里。

**SvelteKit SSG 纯静态站点**：`npm run build` 产出 `build/`（预渲染的 HTML 壳
`index.html`、带哈希的 `_app/` 资源与 `200.html` 回退页），由 Python 客户端
服务（`web_agent`）在**站点根路径** `/` 同源分发——**没有独立的 Node 服务、
没有第二个容器或端口，也没有服务端代理网关**。浏览器直接同源调用
`/api/*`、`/auth/*` 与 SSE 流（与生产同一套路径）。

分发规则在 [`app/api/routes/client_ui.py`](../../app/api/routes/client_ui.py)：
`/` → `index.html`；无扩展名路径 → 预渲染页或 `200.html`；带扩展名的资源找不到
就是 404（绝不回退 HTML 壳）；`/api/**`、`/auth/**`、`/docs/**` 等后端前缀
没命中路由时回 JSON 404。产物目录由 `CLIENT_UI_DIST_DIR` 指定（容器里是
`/app/client_static`，本地默认 `services/client_ui/build`）。

## 页面能力

- 服务端 OIDC 登录，显示当前 username/phone/email，支持登出与 401 回登录。
- **模拟 SSO**（V4.31）：后端 `MOCK_SSO_ENABLED=true` 时，`/api/auth/providers`
  多出一个 `kind="mock"` 的合成项，顶栏显示「模拟 SSO」账号口令表单（默认固定
  账号 `user01` / `666666`），提交走 `POST /api/auth/mock/login`。后端关闭时
  这个表单不出现。
- **真实 OIDC（测试用 SSO IdP，V4.38）**：`/api/auth/providers` 里的 `sso-idp`
  来自数据库里的 OAuth 供应商（`scripts/install_sso_idp_provider.py` 写入），
  登录会跳转到 `services/sso_idp`（独立服务，端口 8007），用 `user01` / `666666`
  走完授权码 + PKCE 再回跳 `/api/auth/oauth/sso-idp/callback`。
- 未登录时首屏只探活 `GET /api/health`，不会去打需要登录态的 `/api/catalog`
  ——所以未登录看到的是登录提示，而不是「后端不可用：请先登录」。
- 创建会话、恢复历史会话和进行中的 run。
- 查看数据库中已启用的 Agent 和 Workflow。
- 按节点展示流式输出，支持发送、取消、主动断线和重连。
- 展示 `event`、`id`/`seq` 和原始 `data`；实时检查 seq 是否单调、连续且无重复。
- 自动在第 5 个事件后断开，再带 `last_seq` 重连，验证恢复链路。

页面交互逻辑在 `src/lib/verification.js`：`mountVerification()` 负责挂载，
**返回卸载清理函数**（关 EventSource、清重连定时器、摘键盘监听与按钮回调），
由 `src/routes/+page.svelte` 的 `onMount` 在组件卸载时调用。

## SSG 是怎么搭的

- `vite.config.ts`：
  - `adapter-static`：`pages: 'build'`、`assets: 'build'`、`fallback: '200.html'`、
    `strict: false`；
  - **没有 `paths.base`**：挂在根路径 `/`（admin-ui 是 `/admin`）；
  - `paths: { relative: false }`：资源引用写成绝对路径 `/_app/...`——`200.html`
    可能被任意深度的未预渲染路径命中，相对路径会解析到不存在的子目录；
  - `csp.mode: 'auto'`：预渲染页自带 `<meta http-equiv="content-security-policy">`
    （hash 放行内联启动脚本；`style-src` 含 `'unsafe-inline'`，因为模板里用了内联
    `style=` 属性，hash 管不到属性）；
  - `server.proxy` 只用于 `npm run dev`：把 `/api`、`/auth` 代理到
    `CLIENT_API_BASE_URL`（默认 `http://127.0.0.1:8000`），让开发时的路径与生产一致。
- `src/routes/+layout.ts`：`ssr = false` + `prerender = true`——壳在构建期生成，
  登录、数据加载与流式渲染都在浏览器完成。
- Python 侧安全头（`app/main.py`）：HTML 响应只补 `frame-ancestors 'none'`
  （完整 CSP 以页面里的 meta 为准，不能叠 `script-src 'self'`，否则启动脚本被拦），
  非 HTML 补基础 `default-src 'self'` 策略与 `X-Frame-Options: DENY` 等。

## 环境变量

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `CLIENT_API_BASE_URL` | **仅 `npm run dev`**：dev server 把 `/api`、`/auth` 代理到哪 | `http://127.0.0.1:8000` |
| `CLIENT_UI_DIST_DIR` | Python 侧读取的静态产物目录（不是本包的运行时配置） | `services/client_ui/build` |

V4.38 起没有 `ORIGIN` / `CLIENT_ALLOWED_ORIGINS` 这类网关配置：浏览器与 API
同源同端口，Origin 校验由 Python 侧按 `AUTH_ALLOWED_ORIGINS`（空 = Host 模式）
统一处理（与 admin-web 相同）。

## 本地运行

```bash
# 只跑前端 dev server（把同源 API 代理到本机 Python 服务 8000）
npm install
npm run dev

# 或者构建静态产物后直接用 Python 服务托管（生产形态）
npm run build
# 然后启动 web_agent：GET / → build/index.html
```

## 校验与构建

```bash
npm run check   # svelte-check
npm test        # vitest（SSG 后 Node 侧无单测，passWithNoTests）
npm run build   # adapter-static，产出 build/：index.html、200.html、_app/**
```

静态分发（根页 / 回退 / 缓存 / 后端前缀 / 目录穿越 / 安全头）的 Python 侧契约
在 [`tests/test_client_static_ui.py`](../../tests/test_client_static_ui.py)。
