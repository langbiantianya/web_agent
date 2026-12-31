# 独立 admin-web

`services/admin_web/` 是独立的管理面 ASGI 服务：**管理面 JSON API、认证动作，
以及 admin-ui（SvelteKit SSG）静态站点的同源分发**。入口为
`services.admin_web.app:app`，默认监听 `8001`。它与客户端 FastAPI 进程
不共享路由树、Cookie 或生命周期，只共享数据库、OAuth provider、用户身份和策略
数据。**它不渲染任何前端页面**——登录页、业务页与工作流画布是
`services/admin_ui` 在构建期预渲染的静态 HTML 壳（V4.12），Python 只做文件分发。

## 架构

```mermaid
flowchart LR
    Browser["浏览器"]
    AdminUI["admin-ui<br/>SvelteKit SSG 静态壳 + _app 资源"]
    Admin["admin-web:8001<br/>JSON API + 认证动作 + 静态分发"]
    ClientUI["client-ui<br/>SvelteKit SSG 静态站点"]
    Client["web_agent:8000<br/>客户端 API + client-ui 静态分发"]

    OAuth["OAuth 管理员<br/>role claim"]
    Password["平台超级管理员<br/>随机 8 位密码"]
    Casbin["Casbin p/g"]
    Pages["页面/组件注册表"]
    DB[("共享数据库")]
    Notify["SMTP / 阿里云 / 腾讯云"]

    Browser -->|"/admin/* 同源请求"| Admin
    Admin -->|"分发 build/ 里的静态文件"| AdminUI
    Browser -->|"/ 与 /api/*"| Client
    Client -->|"分发 build/ 静态文件"| ClientUI
    Browser --> OAuth --> Admin
    Browser --> Password --> Admin
    Admin --> Casbin
    Admin --> Pages
    Admin --> DB
    Admin --> Notify
```

管理面 API 直接调用共享仓储与领域校验（Workflow、Agent、Skill、MCP、LLM、
Tool Audit），不通过浏览器转调客户端 `/api/*`。SvelteKit 静态壳由浏览器直接调
同源 `/admin/api/*`，鉴权、CSRF 与权限判定都在 Python 侧；浏览器不是权限边界。

## 代码结构

```text
services/admin_web/
  app.py                       应用装配：创建 app、lifespan、中间件、注册路由
  common.py                    跨业务域共用的请求处理辅助
  api_support.py               管理面 JSON API 的认证 / CSRF / 权限 / 错误形状
  workflow_api_support.py      工作流 API 的取值适配与响应形状
  workflow_save.py             工作流创建 / 更新的校验准备
  workflow_validation.py       图定义校验与可读错误
  agent_override_validation.py 节点级 Agent 覆盖的工具/技能查库校验（V4.15）
  routes/                      管理面 JSON API + auth + auth_password + admin_ui 静态分发，
                               每个模块暴露 register(app)
```

**Python 不再渲染任何前端页面**（V4.10 阶段 E 下线 Ludic 视图层，画布随后迁进
SvelteKit）：登录页、业务页、工作流画布全部由 `services/admin_ui`（SvelteKit）
渲染。页面路由（`agents` / `llm` / `mcp` / `skills` / `access*` /
`oauth_providers` / `platform_admins` / `preferences` / `undo` / `dashboard` /
`audit` / `workflows` …）、`views/`、`static/` 与画布片段路由整体删除，
`admin-web` 只留下：

- `routes/auth.py`——登录、登出、OAuth 回调与登录 provider 列表（会话与
  CSRF 都在 Python 侧）；
- `routes/auth_password.py`——平台超级管理员的「忘记密码」发信；
- `routes/api*.py`——管理面 JSON API；
- `routes/admin_ui.py`——admin-ui 的 SSG 静态站点分发（V4.12，**必须最后注册**）：
  `/admin/` → `index.html`、`/admin/agents` → `agents.html`、未知无扩展名路径 →
  `200.html`、`_app/immutable/**` 长缓存、带扩展名找不到即 404、`/admin/api/**`
  等后端前缀回 JSON 404、尾斜杠规范化与目录穿越拒绝。

访问控制等共用的判定（`may_bind_permissions`、`mapping_counts` …）放在
`services/admin_web/access_api.py`，偏好白名单放在
`services/admin_web/preference_values.py`——**判定只有一份**。
单个文件仍遵守 350 行上限。

`routes/api.py` 是**给 SvelteKit 前端用的管理面 JSON API**（V4.10）：
`GET /admin/api/session` 返回身份、界面偏好、可见页面与 CSRF 令牌，
`GET /admin/api/dashboard` 返回概览页指标与组件可见性。两者与认证路由共用
同一套 `with_auth` / CSRF / Casbin 判定，差别只有两点：返回 JSON；未认证返回
**401** 而不是 302。**前端不允许出现第二份权限判断**——它只消费这里下发的
「可见页面/组件」用于渲染。

资源域的管理面 API 按域拆成独立模块（`routes/api_agents.py`、
`routes/api_agents_write.py`、`routes/api_llm.py`、`routes/api_skills.py`、
`routes/api_skills_package.py`、`routes/api_tools.py`、`routes/api_mcp.py`、
`routes/api_mcp_write.py`、`routes/api_workflows.py`），
访问控制域另有一组（`routes/api_access.py`、`api_access_components.py`、
`api_access_roles.py`、`api_access_roles_write.py`、`api_access_mappings.py`、
`api_platform_admins.py`、`api_preferences.py`、`api_audit.py`、
`api_undo.py`），共用 `services/admin_web/api_support.py` 里的四个动作：
**认证、CSRF、权限、错误形状**。写操作的 CSRF 令牌从 `X-CSRF-Token` 头取
——服务端持有会话 Cookie 与令牌，浏览器全程不参与。

访问控制那组还共用 `services/admin_web/access_api.py`：权限值解析、权限目录
投影；权限绑定只有全局一组。四组端点各写一遍解析逻辑，迟早会在授权判定上
出现不一致——而漂移方向通常是放行。

权限树（V4.14）的投影与整树保存在 `services/admin_web/access_tree.py`：
`permission_tree()` 把页面定义组织成「导航分组 → 页面 → 权限」三层，
`save_permission_tree()` 先全量校验再写库（`PUT /admin/api/access/pages`）。
拆出来既守住 350 行上限，也让「树里哪些叶子可绑」与保存时的
`may_bind_permissions` 同源。工作流侧的对应守卫是
`workflow_api_support.ensure_workflow_not_orchestration()`：被智能体绑成
编排的工作流不能删、不能停用（409 `workflow_in_use`）。

失败一律是 JSON：`{"code": "<机器码>", "message": "<给人看的话>",
"fieldErrors": {...}}`。机器码稳定（`unauthorized` / `invalid_csrf` /
`not_found` / `duplicate` / `missing` / `invalid_input` / `agent_in_use` /
`endpoint_in_use` / `in_use` / `workflow_in_use` / `tool_in_use` /
`tool_unavailable`），前端据此决定提示、重试还是
跳登录页，**不去解析文案**。

**画布的数据端点**（画布 DOM 与交互在 SvelteKit 里）：

- `GET /admin/api/workflows/{code}`——图定义（`item.definition`）、可用 Agent
  列表（`agents`）与当前主体的写权限（`canWrite`）；
- `POST /admin/api/workflows/validate`——实时校验，不写库；
- `PUT /admin/api/workflows/{code}`——带 `definition` 时校验并保存整张图
  （坐标、label、inputTemplate 原样落库；校验不过回 400 + 逐条错误）。

**删除是硬删除，但可以撤销。** Agent、模型配置、MCP 服务器、工作流与平台
超级管理员在删除前会留快照，删除响应带回 `undoId`；`POST /admin/api/undo/
{entry_id}` 按**资源类型**判定写权限后原样恢复——撤销一个模型配置不该要求
Agent 编辑权。

**路由注册顺序是行为的一部分。** Starlette 首个匹配 path 的路由胜出，所以
顺序固化在 `routes/__init__.py` 的 `register_all` 里，并由
`tests/snapshots/admin/routes.json`（75 条路由条目 / 52 个唯一路径）保序比对。
往 `register_all` 里加域时，插在正确的位置比追加到末尾更重要。

**回归保护有两层：**

- `tests/snapshots/admin/routes.json` 锁住路由表（路径、方法、名字与顺序）——
  Python 侧如果又把页面端点挂回来，这张表会立刻变红；
- `tests/test_admin_structure.py` 锁住结构契约：没有 `views/` / `static/` /
  `workflow_canvas.py`，`common.py` 的公开名、单文件行数与 `app.py` 行数上限、
  以及「域模块不许反向 import 应用模块」这条防循环导入红线。

## 身份链

| 主体 | Cookie/表 | 授权 |
| --- | --- | --- |
| OAuth 管理员 | `wa_admin_session` / `admin_session` | Casbin role + 页面/组件权限 |
| 平台超级管理员 | `wa_super_admin_session` / `super_admin_session` | 全部业务权限 |
| 普通客户端用户 | `wa_session` / `user_session` | 客户端用户接口 |

HTTPS 部署时使用对应的 `__Host-` Cookie。两条管理员 Session 同时出现时，服务会撤销
双方并要求重新登录。OAuth 管理员的角色同步版本和最大同步年龄在每次请求中校验。

## 启动

```bash
python -m alembic upgrade head
uvicorn services.admin_web.app:app --host 0.0.0.0 --port 8001
```

**容器里这一步是自动的**：镜像的 `ENTRYPOINT` 是
`scripts/admin_entrypoint.py`，它先把 `DATABASE_URL` 指向 `ADMIN_DATABASE_URL`
跑一遍 `alembic upgrade head`，成功后再 `exec` 成 `CMD` 里的 uvicorn（SIGTERM
能直达 uvicorn，不留中间进程）。迁移真的失败时容器**不会**带着旧结构启动；
唯一例外是「命令失败但库已经是 head」——那说明多副本里的另一个实例刚迁移完。
迁移由外部流水线负责时，用 `ADMIN_MIGRATE_ON_START=0` 关掉自动迁移。

lifespan 里还会探活一次 studio（`_init_studio_tools`，V4.23）：通了就把
`skill_exec` / `run_code` 注册进 `TOOL_REGISTRY`，工具配置页与智能体保存期
才认这两个工具；没通只记一条 WARNING，**不阻止管理端启动**（管理端只用来
上架与配置工具，studio 挂了也得能打开后台；同一份部署问题由客户端的
`STUDIO_EXEC_REQUIRED=true` 暴露）。这一判断与客户端进程**必须同源**——两边
各自探活同一个 `STUDIO_EXEC_ADDR`，读到的是同一份事实。

首次启动时，如果 `super_admin_account` 中还没有固定 owner `superAdmin`，服务会生成
8 位随机密码、写入 Argon2id 摘要并输出一条 `WARNING` 日志：

```text
首次安装已创建平台超级管理员 superAdmin；初始密码仅本次日志输出：<8位密码>
```

该明文只出现一次，后续重启不会再次生成或记录。首次密码仍在 30 天轮换策略内，因此
部署方必须保护首次启动日志的访问权限。受控环境也可以在首次启动前运行
`python -m scripts.bootstrap_superadmin --stdout` 手工完成初始化。

容器入口：

```bash
docker build -f Dockerfile.admin -t webagent/admin-web:local .
docker run --rm --memory=768m --cpus=1 --pids-limit=256 \
  --env-file .env -p 127.0.0.1:8001:8001 webagent/admin-web:local
```

镜像同时带入 admin-ui 的静态构建产物（`Dockerfile.admin` 的 node 构建段产出，
拷到 `/app/admin_static`，`ADMIN_UI_DIST_DIR` 指向它）。本地直接跑 uvicorn 时不必
设 `ADMIN_UI_DIST_DIR`——默认读仓库内的 `services/admin_ui/build`（先
`cd services/admin_ui && npm run build`）；目录不存在时 `/admin/**` 一律 404，
API 与单测不受影响。

`Ludic 1.x` 要求 Python 3.14，因此 admin 镜像使用独立 Python 运行时；客户端镜像是
另一个独立镜像（两者不共享基础层，也不是同一个构建）。两者都**统一锁定
Python 3.14**：admin 镜像被 `alembic → Mako → PyYAML` 这条链卡住（PyYAML 没有
cp315 轮子），客户端镜像被 `zstandard` / `orjson` 卡住，解锁条件见
[`docs/design/TODO.md`](../../docs/design/TODO.md) 的「Python 3.15 升级」。

## 当前页面

以下页面路径是 `services/admin_ui`（SvelteKit SSG）在构建期预渲染的静态 HTML 壳，
由 `admin-web` 的 `routes/admin_ui.py` 同源分发；页面数据由浏览器里的 SvelteKit
调 `/admin/api/*` 拉取（页面的行为描述保留在这里，便于对照）。

- `/admin/`：概览。
- `/admin/access`：权限管理（V4.18 把原来的「页面权限」「组件权限」「角色与
  权限」三页合成一张「角色 × 权限树」）。左栏是角色列表与新建角色，右栏按
  权限树（导航分组 → 页面 → 组件 → 权限点）给选中角色勾权限；第二个页签配「页面 /
  组件需要哪些权限」（整树一次保存 `PUT /admin/api/access/bindings`，整组替换该
  页面 / 组件的绑定；关键页面不能清空）。
  角色**不分域名**（V4.20）：写接口不再有 `domain` 字段，策略一律写在 Casbin 的
  全局 policy（无域）；支持创建角色（可复制现有角色的
  权限）、原子替换权限、配置角色继承以及在无引用时删除自定义角色。内置角色
  可以调整权限但不能删除；存在成员、映射或子角色引用时也会阻止删除。
- `/admin/access/mappings`：OAuth 外部角色到 Casbin role 的映射；支持新增、
  修改目标角色、启停和删除。变更在下一次 OAuth 角色同步时生效。
- `/admin/platform-admins`：仅 `owner_slot=superAdmin` 可访问的账号管理。
- `/admin/preferences`：Fluent、Cloudscape、Material 主题及深浅色/密度。
- `/admin/workflows`：Workflow 图定义、启停和删除。
- `/admin/workflows/{code}`：Workflow 画布编排器（拖拽节点、连线、条件边、
  属性检查器、实时校验、撤销重做、自动布局）。
- `/admin/agents`：全局 Agent、模型、提示词、工具与 Skill 绑定，以及输出格式（文本/JSON）与可选 JSON Schema。
  表单（V4.22）按「基本信息 / 系统提示词 / 模型与参数 / 能力绑定 / 输出 / 运行状态」
  六节排布，每个输入旁的 `?` 悬浮显示字段说明与填写示例（`HelpTip.svelte`）；
  工具与技能从已有配置里下拉多选（`MultiSelect.svelte`，候选项来自 `options.tools` /
  `options.skills`），停用或未发布的候选项置灰并标出原因。
- `/admin/tools`：工具配置（V4.22 / V4.23）。目录分三组：内置工具
  （`app.core.tools.TOOL_REGISTRY`）、**studio 代码执行**（`OPTIONAL_TOOLS`：
  `skill_exec` 跑技能包脚本、`run_code` 跑模型现场写的代码，都是 studio 可用才
  注册）与 MCP 工具快照（`tool_catalog.py`）。切换每个工具是否「对智能体开放」
  （`tool_setting` 表，没有行 = 默认启用）。停用仍被智能体引用的工具会 409
  `tool_in_use`；来源不可用的工具不能单独启用（409 `tool_unavailable`：MCP 服务器
  停用，或 studio 未就绪）。studio 类工具**不可用时也会列出来**（`available=false`），
  勾不到也绑不上——与「studio 没配就根本不注册」的运行时口径一致。
  **工具本身不在这里定义**——配置里不能写执行逻辑的底线不变（见 `app/core/tools.py`）。
- `/admin/skills`（V4.25）：标准技能包（zip）上传 → 解析预览（不落库）→ 导入
  （默认草稿 + 停用；撞码要显式勾选覆盖）→ 编辑（描述 / license / compatibility /
  正文 / allowed-tools / 运行档 / 状态）→ 管理资源（`scripts/` `references/`
  `assets/` 上传、覆盖、删除）→ 发布启用；列表里多一列「来源」（导入 / 手工）。
  后端端点是 `POST /admin/api/skills/import/preview`、`POST /admin/api/skills/import`
  与 `POST|DELETE /admin/api/skills/{code}/resources`（见 `routes/api_skills_package.py`
  与 `skill_api.py`，设计见 [V4.25](../app/design/v4.25-skill-package-import.md)）。
- `/admin/mcp`：MCP 连接、启停、删除和工具目录刷新。
- `/admin/llm`：LLM 接口优先级、默认模型、启停和只写 API Key；页面说明统一走
  OpenAI 兼容协议，内置 DeepSeek、阿里百炼的接入预设，可从下拉框快速填入表单。
  模型输入框用 `<datalist>` 同时支持下拉候选与自由输入；「获取模型列表」调用
  `GET {base_url}/models`，「测试连接」再发一次 `max_tokens=16` 的最小对话，
  详见 `llm_probe.py`（编辑态 API Key 留空表示沿用库里已存密钥）。
- `/admin/audit`：按 run、工具、来源和结果筛选脱敏工具审计。
- `/admin/oauth-providers`：动态配置客户端和管理端 OIDC Provider，包括 issuer、
  endpoints、client id/secret、scopes、claim、角色同步时效和登录用途。

客户端登录与管理员登录分别只读取 `client_login_enabled=1` 和
`admin_login_enabled=1` 的 Provider。一个 Provider 可以同时服务两端，也可以只开放
其中一端；client secret 只写不读，页面只显示是否已配置。

旧 `/api/admin-users` 统一返回 `410 Gone`。客户端不再接受 `X-Admin-Key`，环境变量
`ADMIN_KEY`、旧管理员仓储、旧请求模型和 Key 轮换逻辑均已删除。OAuth 管理员表只
保留 `app_user` 外键、provider、角色同步状态和 Session 版本；旧数据库列只为平滑迁移
保留，ORM 与业务不再读写。

## 安全约束

- 所有修改请求校验 Origin、双提交 CSRF Cookie 和数据库 Session 中的 CSRF 摘要。
- 同一浏览器同时存在普通用户 Session 时，后台 API 使用
  `X-Admin-CSRF-Token`，防止两套身份共用 `X-CSRF-Token` 时相互覆盖。
- 页面和组件权限由 admin-web 判定，SvelteKit 只渲染下发的可见页面/组件；
  组件隐藏不作为 API 授权边界。
- 画布编排器的校验走 `POST /admin/api/workflows/validate`，与保存共用同一份
  `app/core/workflow_def.py` 规则；前端不自行判断图是否合法。
- 只允许枚举主题、色温、密度、页面 key、组件 key 和权限 object/action。
- 页面与组件权限绑定分别使用唯一键 `(page_code, object_name, action_name)` 与
  `(page_code, component_code, object_name, action_name)`，兼容 SQLite、PostgreSQL
  和 MySQL。
- 平台超级管理员密码只保存 Argon2id 摘要，只能随机生成、重置或按 30 天周期轮换。
- 密码、Session、CSRF、SMTP 和云短信密钥不写日志、页面、URL 或审计正文。
- 首次 owner 密码按安装要求只输出一次启动日志；除此之外，密码和 client secret
  不进入日志。

## 测试

```bash
# 后台行为（登录、权限、CSRF、JSON API）
python -m pytest tests/test_admin_web.py tests/test_migrations.py -q
python -m pytest tests/test_admin_access_management.py -q
python -m pytest tests/test_admin_page_component_access.py -q
python -m pytest tests/test_admin_api_workflows.py tests/test_admin_workflow_canvas.py -q

# 路由表快照 + 「Python 不提供页面端点」守卫
python -m pytest tests/test_admin_snapshots.py tests/test_admin_canvas_island.py -q

# 包结构契约（无视图层/静态资源、行数上限、循环导入红线）
python -m pytest tests/test_admin_structure.py tests/test_admin_complete.py -q
```

路由表快照默认只读；确需重抓基线时设 `ADMIN_SNAPSHOT_UPDATE=1`，并在评审里说明
**为什么**基线该变——正常情况下基线红了是代码该改，不是基线该更新。

完整设计与验收项见 [V4.7 设计](../../app/design/v4.7-oauth-admin.md)。迁移结果：
OAuth 管理员按 Casbin 全局 policy 判权；平台超级管理员绕过 Casbin；普通用户
只能读取 `/api/catalog` 公开摘要。
