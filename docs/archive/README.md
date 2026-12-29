# 文档归档

这里是**已经发生过的事实**：历史实施计划、当时的设计规格、日期化的评审/审计
记录，以及从 TODO 里移出的已完成条目。

归档只做追溯用——里面的文件不再维护，路径、数字与结论都可能与当前代码不一致。
**当前口径以 [设计总目录](../design/README.md)、各模块 README、`proto/` 与测试为准**；
未完成事项只看 [docs/design/TODO.md](../design/TODO.md)。

## 目录

| 子目录 | 内容 |
| --- | --- |
| [plans/](plans/README.md) | 已完成迭代的原始实施计划（implementation plan）：MCP 客户端、Skill 基础、studio 执行、isolated 执行、workflow 画布、admin-ui 组件化、单租户收敛（V4.24）、管理端 P0 安全网 |
| [specs/](specs/) | 当时的设计规格：admin-ui 组件化；管理端可用性与单租户收敛（2026-12-27） |
| [reviews/](reviews/) | 日期化的评审 / 审计记录：`admin-ux-review-2026-11-10.md`、`admin-ui-layout-audit-2026-11-11.md`、`admin-e2e-test-cases.md`、`design-review-2026-12-27.md`（全仓设计审查 35 条，S/I/M 已随 V4.24 与阶段 1 处置完毕），以及 `audit/` 里的脚本、`results*.jsonl` 与截图 |
| [completed/](completed/) | 从 [docs/design/TODO.md](../design/TODO.md) 移出的已完成条目：SvelteKit 迁移、账号与会话、平台与工具链 |

## 归档规则

- 带日期、描述一次性过程、或已被后续版本取代的文档 → 放这里；仍在生效的说明
  放在代码目录的 README 或对应版本设计页。
- 归档文件里的相对链接按「归档前所在的目录深度」写，移动时保持深度一致即可
  继续点开；需要指向当前文档时用 `../../design/...` 这类路径。
- 进行中的计划不放这里；阶段性收尾后再移入 `plans/`。
- 引用归档内容前，先找对应的版本页或模块 README 确认现在的口径。