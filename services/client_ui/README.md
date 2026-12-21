# client_ui —— 客户端功能验证台（SvelteKit）

客户端功能验证台的前端：原 `web/index.html` 的单文件页面迁到这里。
**浏览器只访问本服务**——`/api/*`、`/auth/*` 与 SSE 流由
`src/hooks.server.ts` 在服务端反向代理给 Python 客户端服务（`web_agent`）。
Python 侧不再返回任何页面（`GET /` 是 404）。

## 页面能力

- 服务端 OIDC 登录，显示当前 username/phone/email，支持登出与 401 回登录。
- 创建会话、恢复历史会话和进行中的 run。
- 查看数据库中已启用的 Agent 和 Workflow。
- 按节点展示流式输出，支持发送、取消、主动断线和重连。
- 展示 `event`、`id`/`seq` 和原始 `data`；实时检查 seq 是否单调、连续且无重复。
- 自动在第 5 个事件后断开，再带 `last_seq` 重连，验证恢复链路。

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
| `AUTH_ALLOWED_ORIGINS` | 配了显式 Origin 白名单时原样转发浏览器 Origin；没配则把 Origin 改写成后端自己的 origin | 空 |

## 转发规则

`src/hooks.server.ts` 只代理 `/api/*`、`/api` 与 `/auth/*`（含 SSE：直接透传
`upstream.body`），保留 Cookie、Accept、Content-Type、CSRF 与 `Set-Cookie`。
其余路径由 SvelteKit 渲染。

## 校验与构建

```bash
npm run check
npm run build
```

`npm run build` 产出 `build/`（adapter-node），容器入口为
`node build/index.js`。
