# 多 Agent 协作 Web 服务

基于 Python、FastAPI 和 LangGraph 的多 Agent 协作服务。Agent 与 Workflow 以数据库配置
驱动，多个节点按 DAG 并行或串行执行，通过 SSE 输出实时事件并支持断线续传；客户端
验证台是独立的 SvelteKit 前端，管理后台是 SvelteKit 预渲染的静态站点（SSG，
由 admin-web 同源托管），**Python 不再渲染任何前端页面**。

> **文档入口：[docs/README.md](docs/README.md)**。模块说明放在对应代码目录的 README 里；
> 本页只保留简介、最小启动与系统边界图。

## 系统边界

```mermaid
flowchart LR
    Client["浏览器 / API 客户端"]
    ClientUI["client-ui<br/>SvelteKit 客户端验证台"]

    subgraph Main["web_agent"]
        API["FastAPI + SSE<br/>（不渲染页面）"]
        Runtime["LangGraph + AgentRunner"]
    end

    subgraph Admin["独立管理面"]
        AdminUI["admin-ui<br/>SvelteKit SSG 静态站点"]
        AdminWeb["admin-web<br/>JSON API · 认证 · Casbin · 静态分发"]
    end

    DB[("数据库")]
    Redis[("Redis（可选）")]
    LLM["OpenAI 兼容模型"]

    subgraph Exec["脚本执行边界"]
        Studio["studio"]
        Dispatcher["studio-dispatcher"]
        Sandbox["一次性 sandbox"]
    end

    Client --> ClientUI
    ClientUI -->|"/api/* /auth/* 服务端转发"| API
    Client -->|"/admin/*（同源）"| AdminWeb
    AdminWeb -->|"分发 build/ 静态文件"| AdminUI
    AdminWeb --> DB
    API --> Runtime
    Runtime --> DB
    Runtime <--> Redis
    Runtime --> LLM
    Runtime -->|"gRPC"| Studio
    Studio --> Dispatcher
    Dispatcher --> Sandbox
```

完整架构图见 [主服务架构总览](app/README.md#架构总览)。

## 最小启动

```bash
copy .env.example .env
python run.py
```

`python run.py` 只起 Python 客户端 API——**它不返回任何前端页面**（`GET /` 是 404）。
客户端页面由 `client-ui`（SvelteKit）渲染，管理页面是 admin-ui 的 SSG 静态站点
（由 admin-web 同源分发）。用完整栈启动：

```bash
docker compose -f deploy/docker-compose.stack.yml --env-file .env up -d --build
```

启动后访问：

- 客户端验证台（client-ui，SvelteKit）：<http://127.0.0.1:8000/>
- 后台管理（admin-web 托管 admin-ui 的 SSG 静态站点）：<http://127.0.0.1:8001/admin/>
- OpenAPI（Python 客户端 API）：<http://127.0.0.1:8000/docs>

独立后台首次启动会自动创建 `superAdmin`，随机密码只在首次创建时的启动日志中输出；
后续重启不会重复生成或打印。客户端和管理端的 OIDC Provider 都在
`/admin/oauth-providers` 动态配置。

## 文档去哪看

| 想做什么 | 去哪 |
| --- | --- |
| 浏览全部文档 | [docs/README.md](docs/README.md) |
| 改代码：模块说明 | [app/README.md](app/README.md)、[services/README.md](services/README.md) 及各子目录 README |
| 设计由来与版本演进 | [docs/design/README.md](docs/design/README.md) |
| 还没做的事 | [docs/design/TODO.md](docs/design/TODO.md) |
| 测试怎么跑 | [docs/testing/README.md](docs/testing/README.md)、[tests/README.md](tests/README.md) |
| 部署与安全配置 | [deploy/README.md](deploy/README.md) |
| 历史计划 / 旧评审记录 | [docs/archive/README.md](docs/archive/README.md) |

## 文档维护约定

- 文档跟着代码走：模块说明放在对应目录的 README，根 README 与 `docs/` 下的几份
  总目录（[docs/README.md](docs/README.md)、[设计总目录](docs/design/README.md)、
  [TODO](docs/design/TODO.md)、[归档索引](docs/archive/README.md)）只做目录与简介。
- 新增模块时同时新增 `README.md`，并在 [docs/README.md](docs/README.md) 补充入口。
- 主设计按版本拆分；新增迭代写新版本页，并在设计总目录登记「新增、替换、移除」。
- 未完成事项只写进 [docs/design/TODO.md](docs/design/TODO.md)；做完就移出并归档到
  [docs/archive/completed/](docs/archive/completed/)。日期化的过程记录进
  [docs/archive/](docs/archive/README.md)。
- Python 函数必须有 docstring；文档移动后同步更新代码、测试与脚本中的路径引用。

函数注释覆盖率检查：

```bash
python scripts/check_docstrings.py
```