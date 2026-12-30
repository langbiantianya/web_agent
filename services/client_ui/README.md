# client_ui —— 客户端功能验证台（SvelteKit）

客户端功能验证台的前端：原 `web/index.html` 的单文件页面迁到这里。
**浏览器只访问本服务**——`/api/*`、`/auth/*` 与 SSE 流由
`src/hooks.server.ts` 在服务端反向代理给 Python 客户端服务（`web_agent`）。
Python 侧不再返回任何页面（`GET /` 是 404）。

## 页面能力

- 服务端 OIDC 登录，显示当前 username/phone/email，支持登出与 401 回登录。
- **模拟 SSO**（V4.31）：后端 `MOCK_SSO_ENABLED=true` 时，`/api/auth/providers`
  多出一个 `kind="mock"` 的合成项，顶栏显示「模拟 SSO」账号口令表单（默认固定
  账号 `user01` / `666666`），提交走 `POST /api/auth/mock/login`。后端关闭时
  这个表单不出现。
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

## 本地运行

```bash
npm install
CLIENT_API_BASE_URL=http://127.0.0.1:8000 npm run dev
```

默认端口 5173；生产镜像监听 3000，compose 把宿主 `8000` 映射到它。

## 环境变量

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `CLIENT_API_BASE_URL` | Python 客户端服务的**容器内**地址 | `http://127.0.0.1:8000` |
| `ORIGIN` | 对外公开地址（adapter-node 推导 origin 用） | — |
| `CLIENT_ALLOWED_ORIGINS` | 允许向本服务发跨源写请求的额外浏览器 Origin（逗号分隔）；同源永远放行 | 空 |

`AUTH_ALLOWED_ORIGINS` **不是**这个服务的配置：它是 Python 侧的同源校验策略。
本服务通过 `GET /api/auth/origin-policy` 读取它实际生效的模式（见下节），
不需要、也不应该在 client-ui 的容器里再配一份。

## 转发规则

`src/hooks.server.ts` 代理 `/api/*`、`/api` 与 `/auth/*`，其余路径由 SvelteKit 渲染。

- **请求头**：透传 Cookie、Content-Type、Accept、`X-CSRF-Token` 与
  `Last-Event-ID`（SSE 续传靠它，漏了每次重连都会从头再来）。
- **Origin 分层校验**：
  1. 浏览器 → SvelteKit：`Origin` 必须等于 `event.url.origin`，或落在
     `CLIENT_ALLOWED_ORIGINS` 里；不通过直接 **403**，不碰上游。
  2. SvelteKit → Python：按 `GET /api/auth/origin-policy` 返回的
     `{"mode": "allowlist" | "host", "origins": [...]}`（缓存 5 分钟，读不到
     时退回 `host`）决定转发哪个 `Origin`——
     - `allowlist` 模式（Python 配了 `AUTH_ALLOWED_ORIGINS`）：**原样转发**浏览器 Origin；
     - `host` 模式（没配）：**改写成** Python 自己的 origin（内部地址）。

     两种模式的改写方向相反，见 `src/lib/server/origin.ts` 的注释。
- **超时**：普通 API 30 秒；SSE（`/stream` 或 `Accept: text/event-stream`）
  不设超时——它是长连接，加超时会被硬生生切断。策略请求本身 5 秒。
- **响应**：透传正文流（SSE 直接透传 `upstream.body`）、Content-Type、
  Cache-Control、Location、`X-Accel-Buffering`、Content-Disposition 与逐条
  `Set-Cookie`。

## 校验与构建

```bash
npm test        # vitest：origin 策略 / 转发 / 网关钩子
npm run check   # svelte-check
npm run build   # adapter-node，产出 build/
```

`npm run build` 产出 `build/`（adapter-node），容器入口为
`node build/index.js`。构建产物把运行期代码都打进去了，运行段只需要生产依赖。