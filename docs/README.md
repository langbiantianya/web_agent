# 文档总目录

这里是**文档的唯一总入口**。文档按「跟着代码走」组织：每个模块的说明放在对应
代码目录的 README 里，本页与少数几份总目录只负责导航与简介。

- 想知道项目是什么、怎么最快跑起来 → [根 README](../README.md)
- 想改某块代码 → 从下面的「模块文档」进对应目录的 README
- 想看设计由来与版本演进 → [设计总目录](design/README.md)
- 想知道还没做什么 → [设计 TODO](design/TODO.md)
- 想找历史记录（旧计划 / 日期化评审 / 已关闭的 TODO）→ [文档归档](archive/README.md)

## 模块文档（跟着代码走）

| 模块 | 文档 | 内容 |
| --- | --- | --- |
| 主服务 | [app/README.md](../app/README.md) | 架构图、快速开始、配置、模块地图 |
| API | [app/api/README.md](../app/api/README.md) | REST 接口、SSE ticket、事件协议、恢复策略 |
| 核心运行时 | [app/core/README.md](../app/core/README.md) | Workflow、LangGraph、审批、工具、Redis 和敏感内容过滤 |
| 客户端验证台 | [services/client_ui/README.md](../services/client_ui/README.md) | 客户端功能验证台（SvelteKit **SSG**）：静态壳由 web-client 在根路径同源分发，浏览器直连 `/api/*`；没有 Node 网关 |
| 测试用 SSO IdP | [services/sso_idp/README.md](../services/sso_idp/README.md) | 独立 OIDC 测试 IdP（`user01` / `admin`，口令 `666666`）：discovery / authorize / token / jwks，验证 admin 与 client 的 SSO |
| 独立服务拓扑 | [services/README.md](../services/README.md) | studio、dispatcher、sandbox 的拓扑与信任边界 |
| admin-web | [services/admin_web/README.md](../services/admin_web/README.md) | 管理面 JSON API、认证动作、Casbin 与平台超级管理员，以及 admin-ui 静态站点的同源分发（**不渲染页面**） |
| admin-web 路由 | [services/admin_web/routes/README.md](../services/admin_web/routes/README.md) | `routes/` 下每个模块负责哪些端点 |
| admin-ui | [services/admin_ui/README.md](../services/admin_ui/README.md) | 管理后台前端（SvelteKit **SSG**）：全部页面（登录、业务页、工作流画布）预渲染成静态壳，由 admin-web 同源分发 |
| studio | [services/studio/README.md](../services/studio/README.md) | 脚本执行、档位、资源限制和运维入口 |
| studio 设计 | [services/studio/design/README.md](../services/studio/design/README.md) | gRPC 契约、进程隔离、沙箱和部署设计 |
| dispatcher | [services/dispatcher/README.md](../services/dispatcher/README.md) | isolated 档控制面、HTTP 接口和环境变量 |
| sandbox | [services/sandbox/README.md](../services/sandbox/README.md) | 一次性执行容器、控制帧和容器安全属性 |
| 脚本 | [scripts/README.md](../scripts/README.md) | 数据、压测、模型训练、proto 与文档检查 |
| 性能报告 | [scripts/PERFORMANCE.md](../scripts/PERFORMANCE.md) | 实测吞吐、并发容量和压测偏差 |
| 测试 | [tests/README.md](../tests/README.md) | 测试层次、并行隔离和端到端验证 |
| Proto | [proto/README.md](../proto/README.md) | 唯一契约来源、桩代码生成和一致性检查 |

## 设计

| 文档 | 内容 |
| --- | --- |
| [设计总目录](design/README.md) | 当前状态、文档地图、版本演进（V1–V4.24）、已移除/已替换方案、按任务定位，以及[发布说明：单租户收敛（V4.24）](design/README.md#发布说明单租户收敛v424) |
| [设计 TODO](design/TODO.md) | **唯一**的未完成事项清单（只留未完成项） |
| [主服务设计索引](../app/design/README.md) | V1–V4.23 的阅读顺序与章节映射（V4.24 无新页，见设计总目录发布说明） |
| [服务设计索引](../services/studio/design/README.md) | studio 服务侧设计 |

## 测试

| 文档 | 内容 |
| --- | --- |
| [测试文档索引](testing/README.md) | 当前有效的测试文档 + 历史评审记录的去向 |
| [tests/README.md](../tests/README.md) | 测试层次与运行方式 |
| [端到端验收手册](../scripts/e2e-agent-skill-mcp-workflow.md) | 26 条 E2E 用例，与 `scripts/e2e_agent_skill_mcp_workflow.py` 同目录 |

## 部署与运维

| 文档 | 内容 |
| --- | --- |
| [deploy/README.md](../deploy/README.md) | Docker Compose、端口归属、Origin 转发、安全配置 |
| [deploy/PITR.md](../deploy/PITR.md) | PostgreSQL 物理备份与时间点恢复 |

## 契约与脚本

| 文档 | 内容 |
| --- | --- |
| [proto/README.md](../proto/README.md) | gRPC 契约唯一来源与桩生成 |
| [scripts/README.md](../scripts/README.md) | 运维脚本、数据工具、压测与文档检查 |

## 历史归档

| 文档 | 内容 |
| --- | --- |
| [archive/README.md](archive/README.md) | 归档总索引与规则 |
| [archive/plans/](archive/plans/README.md) | 已完成迭代的原始实施计划 |
| [archive/specs/](archive/specs/) | 当时的设计规格 |
| [archive/reviews/](archive/reviews/) | 日期化的评审 / 审计记录与截图产物 |
| [archive/completed/](archive/completed/) | 从 TODO 移出的已完成条目 |

## 按任务查找

| 我要做什么 | 从哪里开始 |
| --- | --- |
| 第一次启动项目 | [app/README.md](../app/README.md#快速开始) |
| 调接口或接入 SSE | [app/api/README.md](../app/api/README.md) |
| 配置 Workflow 或排查 run | [app/core/README.md](../app/core/README.md) |
| 修改客户端验证台（SSG 静态站点 / 同源 API） | [services/client_ui/README.md](../services/client_ui/README.md) |
| 验证 admin 与 client 的 SSO 登录（测试用 SSO IdP） | [V4.38](../app/design/v4.38-client-ui-ssg-and-sso-idp.md) 与 [services/sso_idp/README.md](../services/sso_idp/README.md) |
| 修改管理后台页面或画布 | [services/admin_ui/README.md](../services/admin_ui/README.md) |
| 改管理面 JSON API | [services/admin_web/README.md](../services/admin_web/README.md) 与 [routes/README.md](../services/admin_web/routes/README.md) |
| 配置用户 OAuth 或排查登录态 | [V4.6 用户 OAuth](../app/design/v4.6-user-oauth-conversation.md) |
| 设计独立 admin-web、平台超级管理员或管理员体系 | [V4.7 管理员体系与 UI](../app/design/v4.7-oauth-admin.md) |
| 编辑工作流画布或排查流程校验 | [V4.8 Workflow 可视化编排器](../app/design/v4.8-workflow-visual-editor.md) |
| 配置 Agent 的 JSON 输出或结构要求 | [V4.9 Agent JSON 响应值配置](../app/design/v4.9-agent-json-response.md) |
| 迁移后台前端到 SvelteKit 或改管理面 API 契约 | [V4.10 后台前端迁移到 SvelteKit](../app/design/v4.10-sveltekit-admin-ui.md) |
| 改 admin-ui 的 SSG 构建/静态分发规则（admin-web 同源托管静态文件） | [V4.12 admin-ui 改为 SSG](../app/design/v4.12-admin-ui-ssg.md) |
| 排查客户端账号与管理账号的权限边界 | [V4.11 权限域分离](../app/design/v4.11-account-separation.md) |
| 接入 Skill 脚本或 MCP | [app/core/README.md](../app/core/README.md#审批与工具) |
| 部署脚本执行服务 | [deploy/README.md](../deploy/README.md) |
| 运行测试或压测 | [tests/README.md](../tests/README.md) 与 [scripts/README.md](../scripts/README.md) |
| 修改 studio 契约 | [proto/README.md](../proto/README.md) |
| 查版本演进或已移除方案 | [docs/design/README.md](design/README.md) |
| 继续开发设计能力 | [docs/design/TODO.md](design/TODO.md) |
| 找历史计划 / 旧评审记录 | [docs/archive/README.md](archive/README.md) |

## 文档约定

- **文档跟着代码走**：模块说明写在对应模块目录的 README 里；本页、根 README、
  设计总目录、TODO 与归档索引只做目录与简介。
- 新增模块时同时新增 `README.md`，并在本页补充入口。
- 主设计按版本拆分；新增迭代写新版本页，并在设计总目录登记「新增、替换、移除」。
- 未完成事项只写进 [design/TODO.md](design/TODO.md)；做完就移出，并按主题归档到
  [archive/completed/](archive/completed/)。
- 带日期 / 一次性过程 / 已被取代的文档 → [archive/](archive/README.md)。
- Python 函数必须有 docstring；新增或修改公共函数时补充参数、返回值、异常和副作用说明。
- 文档移动后同步更新代码、测试和脚本中的路径引用（`scripts/check_proto_contract.py`
  会逐字对照 `proto/` 与设计片段）。

函数注释覆盖率检查：

```bash
python scripts/check_docstrings.py
```