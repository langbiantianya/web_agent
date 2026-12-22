# 主服务设计（兼容入口）

主设计已按版本拆分，当前最新版本为 V4.13；**唯一的设计总入口**是
[docs/design/README.md](../docs/design/README.md) 与
[app/design/README.md](design/README.md)（按版本列的阅读顺序）。

- [设计总目录](../docs/design/README.md)（跨服务：主服务 / studio / 配套设计 / 版本演进 / 已移除方案）
- [主服务设计索引](design/README.md)（V1–V4.13 的阅读顺序）
- [设计 TODO](../docs/design/TODO.md)（**唯一**的未完成事项清单）

版本页一览：

| 版本 | 文档 |
| --- | --- |
| V1 | [单实例基础版](design/v1-foundation.md) |
| V2 | [多实例与 LangGraph](design/v2-multi-instance.md) |
| V3 | [编排、审批、工具与安全](design/v3-orchestration.md) |
| V4 | [MCP、Skill 与脚本执行](design/v4-tools-skills.md) |
| V4.1 | [数据库 LLM 接口与故障切换](design/v4.1-llm-endpoints.md) |
| V4.2 | [后台治理与运行期维护](design/v4.2-admin-maintenance.md) |
| V4.3 | [工具审计与结果持久化](design/v4.3-tool-audit.md) |
| V4.4 | [治理、审批与运行时收口](design/v4.4-governance-runtime.md) |
| V4.5 | [备份恢复、沙箱准入与成本闭环](design/v4.5-recovery-governance.md) |
| V4.6 | [用户 OAuth 登录与会话历史归属](design/v4.6-user-oauth-conversation.md) |
| V4.7 | [独立 admin-web、Casbin RBAC 与 Ludic SSR](design/v4.7-oauth-admin.md) |
| V4.8 | [Workflow 可视化编排器](design/v4.8-workflow-visual-editor.md) |
| V4.9 | [Agent JSON 响应值配置](design/v4.9-agent-json-response.md) |
| V4.10 | [后台前端迁移到 SvelteKit](design/v4.10-sveltekit-admin-ui.md) |
| V4.11 | [客户端账号与管理账号的权限域分离](design/v4.11-account-separation.md) |
| V4.12 | [admin-ui 改为 SSG，由 admin-web 同源托管](design/v4.12-admin-ui-ssg.md) |
| V4.13 | [Agent 运行时上下文与工具闭环收尾](design/v4.13-agent-runtime-context.md) |

本章节目录保留为兼容路径。当前实现说明在各自代码目录的 README 里（如
[app/api/README.md](api/README.md)、[app/core/README.md](core/README.md)、
[services/admin_web/README.md](../services/admin_web/README.md)）；新内容应写入
对应版本文件或模块 README，未完成事项统一写入 [TODO](../docs/design/TODO.md)。