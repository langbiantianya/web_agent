# admin_ui —— SvelteKit 管理端（V4.10）

后台前端的下一代实现：**SvelteKit 3 + Svelte 5（runes）+ TypeScript**。

## 它负责什么

只负责**渲染与交互**：页面布局、表单、列表、主题与语言。

## 它不负责什么

**鉴权与授权仍然只有 Python 那一侧**（`services/admin_web`）：

- 会话 Cookie 的签发与校验；
- CSRF 三方校验（Cookie + 表单 + Session 摘要）；
- Casbin 页面/组件级权限判定；
- 审计写入、通知发送、超级管理员口令轮换。

浏览器**永远不直接访问 Python 管理端**：所有请求都经 `src/lib/server/admin-api.ts`
在服务端转发，Cookie 不出服务端，CSRF 令牌由服务端持有。

## 迁移状态

迁移**已完成**（V4.10 阶段 A–E + 画布收尾）：**所有页面**都由本工程渲染——
登录页、业务页、错误页与工作流画布。`admin-web` 只剩管理面 JSON API 与认证
动作，**不再渲染任何前端页面**（没有 `views/`，也没有 `/admin/static`）。

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| A | 工程骨架、主题令牌、i18n 词典、会话装载、概览页 | ✅ 已完成（含与真实 admin-web 的联调） |
| B | 资源页（agents / skills / mcp / llm / workflows） | ✅ 已完成（五页全部迁移） |
| C | 访问控制页（pages / components / roles / mappings / platform-admins / preferences / audit） | ✅ 已完成（七页全部迁移，含浏览器实测） |
| D | workflow 画布 | ✅ 已完成（画布 DOM 与交互直接由本工程渲染；脚本在 `static/workflow-editor*.js`） |
| E | 下线 Ludic 视图层，登录页与画布收尾 | ✅ 已完成（`admin-web` 收敛为纯 JSON API + 认证动作） |

**归属仲裁点在 `src/hooks.server.ts`**：

- `PYTHON_OWNED_PATHS`（`/login/super-admin`、`/login/oauth`、`/auth`、
  `/super-admin/forgot-password`）在服务端转发给 `admin-web`——会话 Cookie、
  CSRF、Argon2 校验与 OAuth 回调都在 Python 侧；
- `/admin/health` 与 `/admin/login` 是公开路径：不装载会话、不跳转；
- 其余路径**只由 SvelteKit 处理**，未知路径渲染 404 错误页（不再回退给 Python）；
- 登出由 `routes/logout/+server.ts` 带服务端 CSRF 调用 Python，再把清理
  Cookie 原样带回浏览器。

设计与取舍见 [V4.10：后台前端迁移到 SvelteKit](../../app/design/v4.10-sveltekit-admin-ui.md)。

## 本地运行

```bash
npm install
ADMIN_API_BASE_URL=http://127.0.0.1:8001 npm run dev
```

打开 <http://127.0.0.1:5173/admin/>。未登录会被 303 到登录页
（`/admin/login`，由本工程渲染）。

## 部署

镜像在 `services/admin_ui/Dockerfile`：两段构建——构建段装全量依赖跑
`vite build`，运行段只留生产依赖与产物（非 root、只读 rootfs）。

容器编排在 `deploy/docker-compose.stack.yml` 与
`deploy/docker-compose.admin.yml`。**对外端口归本容器**（`8001` → 容器内
`3000`）：它接管 `/admin/*` 的**全部页面**，只有 Python 独占的认证动作与
OAuth 回调在服务端转发给 `admin-web`；`admin-web` 只在 compose 网络内可达。

环境变量：

| 变量 | 作用 |
| --- | --- |
| `ADMIN_API_BASE_URL` | 管理端（Python）的**容器内**地址，如 `http://admin-web:8001` |
| `ORIGIN` | 对外公开地址；`adapter-node` 用它推导 origin（见下） |
| `ADMIN_ALLOWED_ORIGINS` | 浏览器侧额外放行的跨源 Origin（逗号分隔）；同源永远放行，默认空 |
| `PORT` / `HOST` | 监听地址与端口，默认 `3000` / `0.0.0.0` |

**Origin 是分层校验的**（`src/lib/server/origin.ts`）：浏览器 → SvelteKit 由本
服务校验（同源或 `ADMIN_ALLOWED_ORIGINS`，不通过 403）；SvelteKit → Python 按
`GET /admin/api/origin-policy`（缓存 5 分钟）返回的模式决定转发哪个 Origin——
`allowlist` 模式原样转发浏览器 Origin，`host` 模式改写成 `admin-web` 自己的
origin。两种模式的改写方向相反，写反了所有写请求都会被 Python 拒掉。
`AUTH_ALLOWED_ORIGINS` 是 Python 侧的策略来源，**不要**在 admin-ui 容器里配它。

**必须设 `ORIGIN`**（填管理端的公开地址，如 `http://192.168.5.16:8001`）：
`adapter-node` 在没有 `PROTOCOL_HEADER` 时**默认按 https 推导** origin，
而直连部署是 http——推导出来的 origin 与浏览器发来的对不上，SvelteKit
自带的 CSRF 校验会把所有表单 POST 拒掉（`Cross-site POST form submissions
are forbidden`），登录直接失败。放在 TLS 终止的反代后面时改成设
`ORIGIN` 为 https 的公开地址即可。

## 校验与测试

```bash
npm run check   # svelte-check + tsc
npm run test    # vitest（paths / origin / i18n / llm 预设 / 路由处理函数）
npm run build   # 生产构建
```

`tests/` 下的 vitest 覆盖纯函数（路径安全、Origin 策略、i18n 文案、LLM 预设）
与 `+server.ts` 处理函数（登出、语言回跳、画布保存与校验、LLM 探测）。
画布脚本的纯逻辑另有 `tests/js/workflow-editor*.test.mjs`（根目录 `node --test`）。

## 目录

```
src/
├── app.css                    # Tailwind 4 + 主题令牌
├── hooks.server.ts            # 代理 Python 独占路径 + 装载会话
├── lib/
│   ├── i18n.ts                # 双语词典（构建期固定，不做运行时 DOM 翻译）
│   ├── types.ts               # 与 /admin/api/* 对齐的类型
│   ├── workflow-editor.css    # 画布样式（由旧 admin_web/static 迁入）
│   ├── server/admin-api.ts    # 服务端转发客户端
│   └── components/            # 壳层与通用组件
├── routes/
│   ├── +layout.server.ts      # 会话 + 语言
│   ├── +layout.svelte         # 壳层（侧栏 + 顶栏）；登录页用 bare 布局
│   ├── +error.svelte          # 全局错误页
│   ├── +page.svelte           # 概览
│   ├── login/                 # 登录页（OAuth / 超管密码 / 忘记密码）
│   ├── logout/+server.ts      # 登出（带服务端 CSRF 调 Python）
│   ├── health/+server.ts      # 健康探针
│   ├── agents/ skills/ mcp/ llm/ workflows/   # 资源页
│   ├── llm/probe/+server.ts                   # LLM 探测（获取模型列表 / 测试连接）
│   ├── workflows/validate/+server.ts          # 画布实时校验（转发 Python API）
│   ├── workflows/[code]/                      # 画布页（DOM 直接渲染）
│   ├── workflows/[code]/save/+server.ts       # 画布保存（转发 Python API）
│   └── access/pages|components|roles|mappings/, platform-admins/, preferences/, audit/
└── static/
    ├── workflow-editor-core.js  # 画布纯逻辑（无 DOM 依赖）
    └── workflow-editor.js       # 画布 DOM/SVG 渲染与交互
```

## LLM 端点：服务商预设与探测

- **服务商预设**（`src/lib/llm-presets.ts`）：DeepSeek、阿里百炼。选中只预填
  `code` / `name` / `baseUrl`——**不填 Key 与模型**，避免把「预设」写成「凭据」。
  创建表单里的预设下拉框走的是 `lib/components/Field.svelte` 的 `list`
  （原生 `<datalist>`）。
- **探测**（`POST /admin/llm/probe` → Python `POST /admin/api/llm/probe`）：
  - `mode: "models"` 拉取模型列表（给模型输入框做 datalist 候选）；
  - `mode: "test"` 测试连接。上游返回 402 / 429 时先探一次模型列表确认 Key
    与地址可用，再以 `limited` 标记返回（「能连上，只是当前额度受限」）。
  - 编辑态 Key 留空 = 沿用库里已存的密钥（由 Python 解密），不回显也不回传。
  - 失败只回稳定的 `errorCode`（`http_401` / `network` / `timeout` …），
    页面用 `lib/i18n.ts` 的 `probeErrorText()` 本地化，不把上游正文直接吐给用户。
  - 审计只记 `llm.probe`，不写 Key、不写上游响应正文。

## 删除后能撤销

Agent、LLM 端点、MCP 服务器、工作流与平台超级管理员的删除是**硬删除**，但
删除前会留快照：删除响应带回 `undoId`，前端把它放进 `?undo=<id>` 并显示
「撤销删除」条。撤销端点是 `POST /admin/api/undo/{entry_id}`，它按**资源
类型**判定写权限——撤销一个 LLM 端点不该要求 Agent 编辑权。