# 已完成：用户身份、会话归属与账号独立（V4.6 / V4.11）

> 本文件是 [docs/design/TODO.md](../../design/TODO.md) 里**已完成**条目的归档，
> 原「用户身份与会话」「账号独立（V4.11）」两节里勾掉的条目。

> 保留原文只为追溯，**不是当前待办**；当前口径见 [设计总目录](../../design/README.md)。

## 存量 conversation 归属迁移（V4.6 / V4.10）

- [x] **P1：存量 conversation 归属迁移（已完成）**
  归属字段已经**收紧为必填**，旧列 `conversation.user_id` 已删除，配套的显式
  映射与归档工具已就位。

  **已完成**：
  - `app/models/conversation.py`：`owner_user_id` 改为 **NOT NULL**，删掉旧的
    `user_id` 列（客户端自报字段，从未参与认证与查询）；新增
    `owner_assigned_at` / `owner_assigned_by`——写明归属是什么时候、由谁确认的；
  - `app/models/conversation_owner.py`：新增 append-only 的
    `conversation_owner_event` 表。它落在**会话自己的库**里——管理端与客户端是
    两个库，管理端的审计表记不到这里的变更，而给 admin-web 开客户端库的权限
    正是「分库分账号」要禁止的；
  - `scripts/conversation_owner_tools.py`：**盘点 / 显式映射 / 导出归档**三个
    子命令。映射只处理文件里点名的会话，**必须写不可变的 user id**——
    按 username 自动认领等于把 A 的历史送给 B（username 可改名、可复用）；
    每次改动都留痕（谁、何时、从谁改成谁、为什么）；
  - 迁移 `0022`：加列、建留痕表，并在**没有无主会话**的前提下收紧约束。
    有孤儿就**直接失败**并说明该怎么办——带着无主数据继续启动，只会把
    「归属不明」这个既成事实藏得更深；
  - 归档的语义是「导出（含消息正文）后移出在线表」：归属必填之后，在线表里
    不再存在「无主」这个状态；run 记录是运维事实，保留在线上。

  **为什么是命令行工具而不是后台页面**：会话在**客户端库**，管理端连不上它，
  也不该连（「分库分账号」）。工具跑在客户端这一侧，用运维身份执行。

  **生产实测**：客户端库当前 `conversation` 0 行、无主 0 行，迁移 `0022` 直接
  通过。将来若库中出现无主会话，按 `scripts/README.md` 的流程先映射、再归档，
  然后重跑迁移即可。

## 客户端账号与管理账号各自独立（V4.11）

- [x] **P1：客户端账号与管理账号各自独立**
  见 [V4.11：客户端账号与管理账号的权限域分离](../../../app/design/v4.11-account-separation.md)。

  **已完成**：
  - **API 层**：`app/api/router.py` 拆成 `client_router` 与 `admin_router`。
    管理面 JSON API（Agent / Workflow / LLM / MCP / Skill / 工具审计 /
    供应商）整体从**客户端服务**迁到 admin-web，路径不变（`/api/agents` 等），
    由 `services/admin_web/api_app.py` 提供，数据库会话换成管理账号的；
    客户端服务只保留终端用户侧的路由；
  - **数据库层**：`app/core/db_separation.py` 按表划权限域。管理域表
    （`admin_*` / `super_admin_*` / `casbin_rule` / `oauth_role_mapping` /
    `authz_policy_version`）对客户端账号**零权限**；客户端域表按表授 DML，
    `oauth_provider` 只读；**收回默认权限**，防止下一次迁移新建的表自动
    回到共享状态；
  - **工具与接线**：`scripts/separate_db_accounts.py`（`--check` / `--apply`）
    与 `scripts/admin_entrypoint.py` 启动时自动分离；分库部署不做处理；
  - **回归**：`tests/test_db_separation.py` 钉住「客户端应用没有管理面路径」、
    「按表撤/授」「管理域表永不授权」「残留可读会被报出来」。

  **为什么必须动接口面**：只要管理面路由还在客户端服务里，客户端服务就得
  读后台身份表，客户端数据库账号就**必须**保留管理域表的权限——两边的账号
  绑在一起，「各自独立」就无从谈起。
