# 测试文档索引

测试怎么跑、分几层、怎么隔离，写在 [tests/README.md](../../tests/README.md)。
本页只做**测试类文档的目录**，把「现在还生效的」与「历史记录」分开。

## 当前有效

| 文档 | 内容 |
| --- | --- |
| [tests/README.md](../../tests/README.md) | 测试层次、并行隔离、PostgreSQL / Redis / Docker 环境与全量测试入口 |
| [scripts/e2e-agent-skill-mcp-workflow.md](../../scripts/e2e-agent-skill-mcp-workflow.md) | 端到端验收手册（26 条用例）：MiniMax × 智能体 × 技能 × MCP × studio × 工作流——与 `scripts/e2e_agent_skill_mcp_workflow.py` 放在一起 |
| [services/admin_ui/README.md](../../services/admin_ui/README.md) | admin-ui 的 `npm test`（vitest：paths / i18n / llm 模型与预设 / DOM 契约 / 权限树 / 草稿隔离 / toast / confirm / 脏状态 / 未保存徽标）与 `npm run check`；结构守卫在 `tests/test_admin_ui_safety_guards.py`，静态分发与路由契约在 `tests/test_admin_static_ui.py` |
| [services/client_ui/README.md](../../services/client_ui/README.md) | client-ui 的 `npm run check` / `npm test` / `npm run build`（SvelteKit SSG 静态站点，Node 侧无单测）；静态分发契约在 `tests/test_client_static_ui.py` |
| [services/sso_idp/README.md](../../services/sso_idp/README.md) | 测试用 SSO IdP 的 `pytest tests/test_sso_idp.py`（OIDC 授权码 + PKCE、RS256/JWKS、错误分支） |
| [tests/js/](../../tests/js/) | 画布脚本的 `node --test` 用例（`workflow-editor*.test.mjs`） |

## 历史记录（已归档）

日期化的评审与审计记录按时间归档在 [docs/archive/reviews/](../archive/reviews/)：

- [admin-ux-review-2026-11-10.md](../archive/reviews/admin-ux-review-2026-11-10.md)（交互与设计问题、P0/P1 修复记录）
- [admin-ui-layout-audit-2026-11-11.md](../archive/reviews/admin-ui-layout-audit-2026-11-11.md)（布局与主题校验，第 5–7 轮）
- [admin-e2e-test-cases.md](../archive/reviews/admin-e2e-test-cases.md)（按钮级验收用例与多轮实测记录）
- [design-review-2026-12-27.md](../archive/reviews/design-review-2026-12-27.md)（全仓设计审查 35 条：S/I/M 已随 V4.24 与阶段 1 处置完毕）

这些记录里的文件名（`admin-ui.js`、`views/...`）与测试路径（`tests/js/admin-ui-*.test.mjs`）
是当时的快照，已随 V4.10 收尾删除——功能迁到了 `services/admin_ui/tests/`
（`i18n.test.ts`、`llm-presets.test.ts` 等）。回归守卫的现役位置见上表。