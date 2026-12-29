# admin 前端可用性优化 + 彻底去多租户 设计文档

日期：2026-12-27
范围：`services/admin_ui`（SvelteKit 管理端前端）、`services/admin_web`（管理端后端）、
`app/`（客户端服务与共享模型）、`alembic/`（迁移）、`tests/`

## 1. 背景

管理端前端在"能用"层面是完整的：15 个页面、列表 + 表单、权限树、工作流画布、主题与双语。
但从"人用起来顺不顺"的角度审查，问题不是某个页面不好看，而是整个后台缺三样东西：

- **安全网**：破坏性操作一击生效，未保存改动零保护，提交没有状态；
- **反馈**：错误放错位置、越权伪装成 404、会话过期丢上下文、错误文案中英混排；
- **表达**：要人填实现细节（原始 OIDC 字段、JSON Schema、逗号分隔工具名），权限模型答不出"这个角色到底能干什么"。

同时，admin 从未设计多租户，但实现里残留了一套租户机制（管理端可见的范围下拉、隐式的
`?tenantId=` / `X-Tenant-ID`、租户级权限覆盖、Casbin 的 tenant 域、十余张表的 `tenant_id` 列）。
用户要求彻底删除，含数据库迁移。

### 1.1 审查结论（带证据）

审查方式：代码级审查（未实际运行界面截图——需要平台超管凭据）。覆盖 `services/admin_ui/src`
全部页面、壳层、共享组件，以及 `services/admin_web` 与 `app/core` 的租户链路。

**安全网**

| 问题 | 证据 |
|---|---|
| 全站零确认：`confirm(` / `beforeunload` / `beforeNavigate` 在 `services/admin_ui` 零命中 | 全目录检索 |
| 删除角色、删映射、删 OAuth 提供方、归档技能、重置平台管理员口令均无确认 | `routes/access/+page.svelte:226,461`、`routes/access/mappings/+page.svelte:135-143`、`routes/oauth-providers/+page.svelte:83-85`、`routes/skills/+page.svelte:145-150`、`routes/platform-admins/+page.svelte:56-59` |
| 编辑表单在整张列表下方，工具栏搜索/排序/翻页会丢掉 `?edit` 并卸载表单 | `routes/agents/+page.svelte:221-243`、`lib/components/Toolbar.svelte:35-41` |
| 工作流画布无离开确认，未保存只有右下角小字 | `routes/workflows/[code]/+page.svelte` |
| 提交按钮无进行中/禁用状态，成功无提示 | `routes/agents/+page.svelte:250-253`（其余页面同构） |
| 权限页两个标签的草稿互相重置 | `routes/access/+page.svelte:139-168` |

**反馈**

| 问题 | 证据 |
|---|---|
| 错误横幅在页顶、表单在页底，长页面看不到错误 | `routes/agents/+page.svelte:116-120` vs `221` |
| 越权被后端折叠成 404「页面不可用」 | `services/admin_web/api_support.py:146`、`routes/+error.svelte:10-18` |
| 401 跳登录不带回跳地址，登录页 `next` 写死 `/admin/` | `lib/load.ts:33,44`、`routes/login/+page.svelte:186` |
| 后端中文原文直接显示，英文界面中英混排 | `lib/load.ts:47`、`routes/+error.svelte:20`、`lib/api.ts:162` |
| 同一段错误横幅在 12 处复制；无全局加载指示 | 各页面 `border-danger` 横幅 |

**导航与壳层**

| 问题 | 证据 |
|---|---|
| 侧栏分组顺序写死在前端，未知分组被静默丢弃 | `lib/components/Sidebar.svelte:16,23-25` |
| 当前页高亮用路径全等，进画布页或带尾斜杠时无高亮 | `lib/components/Sidebar.svelte:41` |
| 侧栏固定 256px 不可折叠、不吸顶；无响应式 | `lib/components/Sidebar.svelte:29`、`routes/+layout.svelte:32-45` |
| 顶栏身份重复且硬编码中文（普通用户显示成「alice alice」） | `lib/components/Topbar.svelte:17-20` |
| 登录后无处切换语言 | `lib/i18n.ts` 的 `shell.language` 无引用 |

**表单与列表**

| 问题 | 证据 |
|---|---|
| OAuth 提供方要手填 issuer / discovery / 授权 / 令牌 / JWKS / claim 等原始字段，无帮助文案 | `routes/oauth-providers/ProviderForm.svelte:39-151` |
| Agent 输出 Schema 始终是原始 JSON 文本域 | `routes/agents/AgentForm.svelte:329-338` |
| 技能「允许的工具」手填逗号分隔文本 | `routes/skills/+page.svelte:172-177` |
| 模型配置新建/编辑两套结构；MCP 编辑同时显示地址与命令 | `routes/llm/+page.svelte:364-403,499-530`、`routes/mcp/+page.svelte:242-253,293-307` |
| `Field` 的 textarea 分支未传 `required`，必填星号与实际校验不一致 | `lib/components/Field.svelte:52-59` |
| 工具页、OAuth 提供方页无搜索/排序/分页；审计页有 `page/total` 却无翻页控件 | `routes/tools/+page.svelte`、`routes/oauth-providers/+page.svelte`、`routes/audit/+page.svelte:57-108` |
| 审计无操作者/时间/动作筛选与详情 | `routes/audit/+page.svelte:24-60,79-103` |
| 启用/停用按钮有的显示状态、有的显示动作 | `routes/agents/+page.svelte:190-193` vs `routes/tools/+page.svelte:211-213` |
| 概览页只有 4 个不可点击的数字 | `routes/+page.svelte:17-38` |

**权限模型表达**

| 问题 | 证据 |
|---|---|
| 角色只有内部 code，无名称与说明 | `routes/access/+page.svelte:327,385` |
| 权限树只回显直接权限，继承所得不显示 | `routes/access/+page.svelte:142`、`services/admin_web/access_policy.py:189` |
| 角色继承只有裸复选框，无环检测与生效预览 | `routes/access/+page.svelte:65-69,438` |
| 映射页不能改目标角色（后端 `PUT` 支持 `roleCode`） | `routes/access/mappings/+page.svelte:121-143` vs `services/admin_web/routes/api_access_mappings.py:186-194` |

## 2. 目标与非目标

**目标**

1. 管理端不存在任何一击生效的破坏性操作；任何未保存改动在离开前都有确认。
2. 错误看得见、看得懂、定位到字段；英文界面不出现中文原文。
3. 任何列表都能找到任意一行；当前页始终高亮；窄屏可用。
4. 不查文档就能填完表单；能回答"这个角色最终能干什么"。
5. 全仓不再有多租户：没有 `tenant_id` 列、没有租户域、没有 `?tenantId=` / `X-Tenant-ID`、
   没有范围下拉、没有 `tenant` 字样的角色名。

**非目标（明确不做）**

- 视觉重设计、换组件库（保持 Tailwind 手写 + 补共享组件）、移动端专属布局、深色主题重做。
- 不改鉴权模型本身（Casbin + 页面/组件权限树保留，只去域）。
- 不做多租户数据合并工具（本次确认生产库只有 `default`，预检只作安全网）。

## 3. 已定决策

| 决策 | 结论 |
|---|---|
| 去多租户深度 | 全仓彻底删，含 alembic 迁移删列 |
| 优化节奏 | 分阶段，每阶段可独立交付 |
| 组件基线 | 保持 Tailwind 手写，新增共享组件，不引入组件库 |
| 内置角色 `tenant_admin` | 改名为 `admin`，迁移现有数据（casbin 规则、角色继承、OAuth 映射目标） |
| 生产库存量数据 | 确认只有 `default` 租户；预检仍保留为安全网，发现多租户数据即中止 |

## 4. 阶段划分

去多租户放在最前：它改 API 契约、类型与权限页结构，先做能避免后面返工；它也是风险最高的一块。

| 阶段 | 内容 | 独立交付价值 |
|---|---|---|
| 0 | 彻底去多租户（含迁移） | 管理端不再有租户概念，权限模型收敛为全局 |
| 1 | P0 安全网 | 不再有一击生效的破坏性操作，不再静默丢输入 |
| 2 | P1 反馈与错误契约 | 错误看得见、看得懂、定位到字段 |
| 3 | P2 导航与列表 | 任何一行都找得到；当前页始终高亮；窄屏可用 |
| 4 | P3 表单与权限表达 | 不用查文档就能填表；能回答"这个角色到底能干什么" |

## 5. 阶段 0：彻底去多租户

### 5.1 语义变化（必须写进迁移注释与发布说明）

平台明确变成**单租户**：所有用户看得到全部 Agent / 工作流 / 技能 / MCP 服务器。
客户端登录原本只查默认租户的 provider（`app/api/routes/auth.py:114`），因此实际数据恒为 `default`；
管理端原有的显式分区（`?tenantId=`、`X-Tenant-ID`、租户级权限覆盖）随之消失。

### 5.2 预检（只读，先跑）

统计并输出报告，任一项非空即中止迁移，**不做自动合并**：

- 每张带 `tenant_id` 的表：`SELECT DISTINCT tenant_id`（期望只有 `default` / `NULL`）。
- `admin_page_permission` / `admin_component_permission`：同一 `(page_code, [component_code,] object_name, action_name)`
  是否同时存在 `binding_scope='global'` 与 `tenant:*` 行（合并后会撞唯一键）。
- `casbin_rule`：同一 `user:%` 主体在多个 `tenant:*` 域下的 `g` 行。
- `oauth_role_mapping`：`role_code='tenant_admin'` 的行数（改名要覆盖）。
- `oauth_provider`：非 `default` 租户的行（删除后这些 provider 会变成客户端可登录）。

用户已确认生产库只有 `default`，预检预期全绿；它保留是为了让"直接删列"不会静默改变可见性。

### 5.3 Casbin 去域

- 模型改为 `r = sub, obj, act` / `p = sub, obj, act` / `g = _, _`，matcher 去掉 `dom` 与
  `keyMatch2(r.dom, p.dom)`（`app/core/admin_authz.py:15-30`）。
- `can()` 去掉"先查 `tenant:{id}` 再查 `*`"的两级判定（`:149-155`）；`replace_user_roles` /
  `role_rows` / `role_permissions` / `list_policies` 去掉 `tenant_id` 参数（`:157-269`）。
- 迁移折叠 `casbin_rule`：`p` 行 `(v0=sub, v1=obj, v2=act)`、`g` 行 `(v0, v1)`，去重后重写，
  并递增 `authz_policy_version`（参考 `alembic/versions/0026_role_single_domain.py:39-84`）。
- 删除 `ROLE_DOMAIN`（`app/core/admin_authz.py:36`）与 `services/admin_web/access_policy.py` 的再导出。
- 删除 `cross_tenant.read` / `cross_tenant.manage` 权限项（`access_policy.py:48-57`）。

### 5.4 内置角色改名 `tenant_admin` → `admin`

覆盖：`DEFAULT_POLICIES` 与 `DEFAULT_ROLE_INHERITANCE`（`app/core/admin_authz.py:39-74`）、
`BUILTIN_ROLES`（`services/admin_web/access_policy.py:23`）、迁移里的 `casbin_rule`
（`role:tenant_admin` → `role:admin`，含 `p` 行 `v0` 与 `g` 行 `v0`/`v1`）、
`oauth_role_mapping.role_code`、前端 i18n 与测试断言（如 `tests/test_admin_api_roles.py:144`）。

### 5.5 权限绑定去作用域

- 删 `admin_page_permission` / `admin_component_permission` 的 `tenant_id` 与 `binding_scope` 列，
  删 `permission_binding_scope()`（`app/models/admin_control.py:11-13`）。
- 唯一约束改为 `(page_code, object_name, action_name)` 与
  `(page_code, component_code, object_name, action_name)`（`:327-333,366-373`）。
- 读路径只读全局绑定，删除"租户覆盖缺失回落全局"分支（`app/core/admin_access.py:129-184`）。
- 写入点去掉 scope 参数：`services/admin_web/routes/api_access.py:211-212,234`、
  `api_access_components.py:233-234`、`access_binding_tree.py:100,137`、`registry.py:419-420,447-448`。

### 5.6 管理端资源域去租户

- 删 `resolve_tenant_scope` / `TenantScopeError` / `default_tenant` / `TENANT_ID_RE`
  （`app/core/admin_access.py:61-126`）及其调用：`services/admin_web/common.py:212-220`、
  `access_api.py:88-106`、`api_support.py:189-210`。
- 删 `X-Tenant-ID` 依赖（`app/api/admin_deps.py:69-92,119-144`）、`?tenantId=` 查询参数、body `tenantId`。
- repo 去掉 tenant 过滤参数：`app/repo/agent_repo.py`、`mcp_repo.py`、`skill_repo.py`、
  `oauth_provider_repo.py`、`conversation_repo.py`、`run_repo.py`、`tool_audit_repo.py`。
- 会话与审计不再带 tenant：`services/admin_web/routes/api.py:42-51`（`principal.tenantId`）、
  `admin_audit_event.tenant_id`（`app/models/admin_control.py:425`）、`services/admin_web/audit.py`。
- 撤销快照去掉 `tenant_id` 与 `snapshot_tenant_mismatch` 校验（`services/admin_web/deletion.py:49,79,229-259`）。

### 5.7 客户端

- 唯一约束改单列：`app_user`（`app/models/user.py:39-41`）→ `(username)` / `(phone)` / `(email)`；
  `skill`（`app/models/skill.py:72`）→ `(code)`；`oauth_provider`（`app/models/oauth.py:69`）→ `(code)`；
  `conversation`（`app/models/conversation.py:73-75`）→ `(session_id)`。
- `app/api/routes/catalog.py`、`conversation.py`、`run.py`、`tool.py`、`selfcheck.py` 不再按租户过滤。
- `tests/test_catalog_tenant_isolation.py` 改为"全部可见 + 不存在的 agent_code 仍 404"。
- 标签类参数改单值：`app/core/tool_gates.py:137-147` 的 `(tenant, tool)` 闸门键、
  `app/core/mcp/oauth.py:44,174,216` 的锁键、`app/core/ticket.py:41,62` 的 payload、
  `services/studio`、`services/dispatcher`、`services/sandbox` 的配额/成本标签。

### 5.8 前端

- 删范围下拉与相关状态：`routes/access/+page.svelte:43,82-95,154-168,198-207,233,477-494`。
- `lib/access-tree.ts:303-323` 只取全局绑定（`scope` 参数去掉）。
- `lib/types.ts:8,418-420,471,496,506`、`lib/api.ts:693-707`、
  `lib/i18n.ts`（`common.tenant`、`access.workspace.bindings.tenantHint`、"使用组织身份登录"）。
- `tests/access-tree.test.ts` 按新语义更新。

### 5.9 迁移

新增 `alembic/versions/0031_drop_tenant.py`（head = `0030_conversation_active_run.py`）：

- 顺序：预检 → 折叠 `casbin_rule` → 角色改名 → 合并/删除权限绑定的 scope 列与冲突行 →
  删各表 `tenant_id` 列与 `idx_*_tenant_*` 索引 → 改唯一约束。
- 方言：SQLite 走 `render_as_batch`（`alembic/env.py:74`），PostgreSQL / MySQL 按方言分支删约束
  （参考 `0013_user_oauth_conversation_owner.py:187-203`、`0015_retire_admin_api_keys.py:21-29`）。
- `downgrade` 重建列与约束（数据不可恢复，只保证结构可回退）。

### 5.10 测试

`tests/` 共 41 个文件、332 处 tenant 引用。必改的显式断言：

`test_catalog_tenant_isolation.py`、`test_admin_api_access.py`、`test_admin_api_access_workspace.py`、
`test_review_i13_i19.py`、`test_api_admin_auth.py`、`test_admin_undo_ownership.py`、
`test_mcp_oauth.py`、`test_user_oauth.py`、`test_admin_api_roles.py`、
`test_admin_role_inheritance_runtime.py`、`test_crypto_ticket.py`、
`test_conversation_owner_tools.py`、`test_db_concurrency.py`、`test_selfcheck_api.py`、
`test_selfcheck_studio.py`、`test_studio_isolated.py`、`test_dispatcher_quota.py`、
`test_tool_policy.py`、`test_admin_web.py`、`test_oauth_login_guard.py`，
以及 `tests/conftest.py:162,229,239,248,260,276,293` 的夹具与 `X-Tenant-ID` 头。

## 6. 阶段 1：P0 安全网

1. **共享组件**：`lib/components/ConfirmDialog.svelte`（标题 + 后果说明 + 确认/取消，确认按钮危险色）、
   `Button.svelte`（variant + `busy` 禁用 + 进行中文字）、`Toast.svelte`（全局提示栈）、
   `Banner.svelte`、`DirtyGuard.svelte`（`beforeNavigate` + `beforeunload`）。
2. **破坏性操作全部走确认**，文案带资源名与后果（是否被引用、是否影响登录）：
   删角色、删映射、删 OAuth 提供方、归档技能、删 Agent / 模型配置 / MCP / 工作流、
   重置与删除平台管理员。
3. **撤销条改成持久 Toast**：删除成功后弹出，跳转页面后仍可见，直到关闭或超时。
4. **DirtyGuard 接入所有编辑表单与工作流画布**；工具栏的搜索/排序/翻页在有未保存改动时先确认，
   不再静默卸载编辑区。
5. **提交状态**：按钮 `busy` 禁用 + 进行中提示 + 成功后 Toast。
6. **权限页草稿隔离**：两个标签各自草稿，保存/切换不互相重置，脏状态可见。

验收：`services/admin_ui` 内不存在无确认的破坏性操作；任何未保存改动离开前都有确认；
所有提交都有进行中与成功反馈。

## 7. 阶段 2：P1 反馈与错误契约

1. 用 `Banner` / `Toast` 替换 12 处复制的错误横幅；错误显示在表单旁并滚动到第一个错误字段；
   折叠区有错自动展开。
2. **后端错误契约**：返回稳定机器码 + 字段级码，文案交前端词典按语言渲染
   （`docs/design/TODO.md` 已列的 P2）。`ApiError` 保留 `detail` 兜底，不再把中文原文当 `message`。
3. **403 不再伪装 404**：独立"无权限"页，说明缺哪个权限；401 跳登录带 `redirectTo`，
   登录后回到原页；CSRF 失败给"刷新页面重试"；网络超时与后端错误区分。
4. 导航时显示全局加载指示（读 `navigating`）。

验收：英文界面无中文原文；深链登录后回到原页；权限不足与页面不存在可区分。

## 8. 阶段 3：P2 导航与列表

1. **侧栏单一来源**：分组与顺序由后端注册表决定，前端不再维护白名单（未知分组追加在末尾）；
   高亮改前缀匹配并加 `aria-current`；可折叠；窄屏变抽屉；侧栏与顶栏吸顶。
2. **顶栏**：显示当前页名与身份（去重、词典化），语言与主题入口移入顶栏。
3. **列表补齐**：工具、OAuth 提供方、审计加搜索/排序/分页；审计加操作者、时间、动作筛选与详情；
   状态列统一为"状态徽标 + 动作按钮"。
4. **概览页**改成待办卡片：未配模型、近期失败的工具调用、被引用的停用资源、OAuth 登录失败率，点击直达。

验收：任何列表都能找到任意一行；当前页始终高亮；1280px 以下侧栏可收起。

## 9. 阶段 4：P3 表单与权限表达

1. **表单**：OAuth 提供方支持"从发现地址自动填充"并补字段说明；Agent 输出 Schema 在格式为 text 时隐藏
   并给示例；技能"允许的工具"改多选；模型配置与 MCP 的新建/编辑共用同一结构；
   `Field` 的 textarea 分支补 `required`。
2. **权限页**：角色加显示名与描述；权限树标出"继承而来"并给出最终生效权限预览；
   继承加环检测与预览；映射页支持直接改目标角色；权限码显示人读名称。

验收：能回答"这个角色最终能干什么""这个人为什么没权限"；非技术管理员能独立配完一个 OAuth 提供方。

## 10. 组件基线

新增 `lib/components/`：`Button.svelte`、`ConfirmDialog.svelte`、`Toast.svelte`、`Banner.svelte`、
`Table.svelte`、`DirtyGuard.svelte`。把 12 个文件里手工重复 58 次的按钮类名收进 `Button`；
表格样式收进 `Table`。不引入组件库，不改主题令牌（`src/app.css`）。

## 11. 验收与回归

每阶段结束跑：

- `cd services/admin_ui && npm run check && npm run test && npm run build`
- `pytest`（阶段 0 覆盖 5.10 列出的文件 + `tests/test_migrations.py`、`tests/test_mysql_schema_compat.py`、
  `tests/test_postgres_compat.py`）
- 阶段 0 的迁移在 SQLite / PostgreSQL / MySQL 三方言各跑一次，并验证预检在构造出的多租户数据上确实中止。

## 12. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 删列后唯一约束撞数据 | 预检先跑，非 `default` 数据即中止；不做自动合并 |
| Casbin 去域后权限判定变化 | 迁移后立即用现有管理员账号跑一遍页面/组件可见性回归（`tests/test_admin_page_component_access.py`） |
| 非默认租户 provider 变成可登录 | 预检列出；本次确认无此类数据 |
| 客户端隔离语义消失 | 写入发布说明：平台为单租户，全部用户可见全部 Agent/工作流 |
| 前端类型与 API 契约不同步 | 阶段 0 内前后端同批改，SSG 构建失败即暴露 |
| 迁移不可逆（数据丢失） | `downgrade` 只重建结构；上线前在生产库副本上完整演练一次 |

## 13. 未验证 / 待确认

- 审查为代码级，未实际运行界面（需要平台超管凭据）；视觉与响应式问题以代码证据为准，
  实施阶段应在浏览器里复核。
- `services/dispatcher`、`services/studio`、`services/sandbox` 的 tenant 参数属配额/成本标签，
  阶段 0 改为单值时需逐个确认调用方。
- 生产库"只有 `default`"为用户口述确认，预检报告出来前不作为迁移前提。
