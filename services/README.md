# 独立服务模块

`services/` 承载独立管理后台，以及不可信代码执行和容器调度边界。

## 服务拓扑

```mermaid
flowchart LR
    WA["web_agent<br/>客户端 API + client-ui 静态分发 · 持有业务凭据"]
    AW["admin-web<br/>管理面 JSON API · 认证动作 · 静态分发"]
    AUI["admin-ui<br/>SvelteKit 管理端 SSG 静态站点"]
    CUI["client-ui<br/>SvelteKit 客户端验证台 SSG 静态站点"]
    IDP["sso-idp（测试用）<br/>OIDC 授权码 + PKCE"]
    ST["studio<br/>零凭据 · 禁出网"]
    DP["studio-dispatcher<br/>只持有容器运行时凭据"]
    SB["sandbox<br/>一次性执行容器"]
    DB[("共享数据库<br/>身份 · 策略 · 业务状态")]

    WA -->|"gRPC"| ST
    WA --> DB
    AW --> DB
    WA -->|"分发 build/ 静态文件"| CUI
    AW -->|"分发 build/ 静态文件"| AUI
    WA -.->|"OIDC"| IDP
    AW -.->|"OIDC"| IDP
    ST -->|"内部 HTTP"| DP
    DP -->|"固定模板调度"| SB
```

**Python 不再渲染任何前端页面**：管理端页面（含登录页与工作流画布）是
`admin-ui` 在构建期预渲染的 SSG 静态壳，由 `admin-web` 在 `/admin` 下同源分发；
客户端验证台（`client-ui`，V4.38 起同样是 SSG）由 `web_agent` 在根路径同源分发。
两个 Python 进程只提供 API、认证动作、静态文件与 SSE 流。`sso-idp` 是只用于
测试 / 演示的独立 OIDC 身份提供方（`user01` / `admin`，口令 `666666`）。

## 模块

| 模块 | 入口 | 职责 |
| --- | --- | --- |
| [admin-web](admin_web/README.md) | `services.admin_web` | OAuth/Casbin 管理、平台超级管理员、页面/组件权限、管理面 JSON API，以及 admin-ui 静态站点的同源分发（不渲染页面） |
| [admin-ui](admin_ui/README.md) | `services/admin_ui` | 管理后台前端（SvelteKit **SSG**）：全部页面（登录、业务页、工作流画布）预渲染成静态壳，由 admin-web 分发；校验与授权都在 admin-web 侧 |
| [client-ui](client_ui/README.md) | `services/client_ui` | 客户端功能验证台（SvelteKit **SSG**）：静态壳与 `_app` 资源由 web_agent 在根路径同源分发；浏览器直连 `/api/*`，没有 Node 网关 |
| [sso-idp](sso_idp/README.md) | `services.sso_idp` | 测试用 SSO IdP（独立 FastAPI，8007）：OIDC discovery / authorize / token / jwks，固定账户 `user01` / `admin`（口令 `666666`），验证 admin 与 client 的 SSO |
| [studio](studio/README.md) | `services.studio` | 接收已校验脚本，管理进程组、超时、输出和并发 |
| [dispatcher](dispatcher/README.md) | `services.dispatcher` | 提供内部 HTTP 接口并调度一次性沙箱 |
| [sandbox](sandbox/README.md) | 容器入口 | 在独立容器内解析控制帧并运行单个脚本 |

## 信任边界

- `web_agent` 持有 `SECRET_KEY`、数据库配置和模型凭据。
- admin-web 使用独立 Session、容器与通知配置；客户端路由不承载后台页面。
- studio 不注入业务凭据，不挂 Docker socket，默认禁止出网。
- dispatcher 持有容器运行时权限，但只按固定模板创建、启动、读取日志和删除容器；它不执行脚本正文。
- sandbox 以非 root、只读根文件系统、无网络和无特权模式运行。

## 相关文档

- [studio 设计目录](studio/design/README.md)
- [部署说明](../deploy/README.md)
- [主服务文档目录](../README.md)
