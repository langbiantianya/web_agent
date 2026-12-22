# admin_web/routes —— 管理面端点模块地图

`admin-web` **不再渲染任何页面**：这里只有管理面 JSON API（`/admin/api/*`）、
必须由 Python 执行的认证动作，以及 admin-ui（SvelteKit SSG）静态站点的分发。
页面（登录页、业务页、工作流画布、错误页）是 `services/admin_ui` 在构建期预渲染
的静态 HTML 壳，由 [admin_ui.py](admin_ui.py) 在 `/admin` 下同源分发。

- 每个模块暴露 `register(app)`，由 [__init__.py](__init__.py) 按固定顺序装配；
  顺序有契约测试锁定，路由表快照在 `tests/snapshots/admin/routes.json`
  （70 条、48 个唯一路径）。
- JSON API 共用 `services/admin_web/api_support.py` 的 `api_route` / `authorize` /
  `ApiError` / `json_response`：CSRF 校验、Casbin 判定、未认证 **401**（不是 302）
  都在这里统一处理；判定逻辑本身只有一份，页面路由不会再有第二份实现。

## 端点模块

| 模块 | 端点 |
| --- | --- |
| [api.py](api.py) | `GET /admin/api/session`（身份 / 偏好 / 可见页面 / CSRF）、`GET /admin/api/dashboard`、`GET /admin/api/origin-policy`（当前写请求同源校验策略，无需登录，供排查） |
| [api_agents.py](api_agents.py) · [api_agents_write.py](api_agents_write.py) | `GET/POST /admin/api/agents`、`GET/PUT/DELETE /admin/api/agents/{code}`、`POST .../toggle` |
| [api_llm.py](api_llm.py) | `GET/POST /admin/api/llm`、`GET/PUT/DELETE /admin/api/llm/{code}`、`POST .../toggle`（明文 Key 不回显） |
| [api_llm_probe.py](api_llm_probe.py) | `POST /admin/api/llm/probe`：`mode=models` 拉模型列表、`mode=test` 测连接；编辑态 Key 留空沿用库里密钥；失败回稳定 `errorCode`，审计不写 Key 与上游正文 |
| [api_skills.py](api_skills.py) | `GET/POST /admin/api/skills`、`GET/PUT /admin/api/skills/{code}`、`POST .../archive`（更新先写修订快照） |
| [api_mcp.py](api_mcp.py) · [api_mcp_write.py](api_mcp_write.py) | `GET/POST /admin/api/mcp`、`GET/PUT/DELETE /admin/api/mcp/{code}`、`POST .../toggle`、`POST .../refresh`（凭据只写不回显；刷新用独立权限 `mcp_refresh`） |
| [api_workflows.py](api_workflows.py) | `GET/POST /admin/api/workflows`、`GET/PUT/DELETE /admin/api/workflows/{code}`、`POST .../toggle`、`POST /admin/api/workflows/validate`（只校验、不落库；PUT 接受 `definition` 整图并校验 `name`/`description`/`enabled`） |
| [api_oauth_providers.py](api_oauth_providers.py) | `GET/POST /admin/api/oauth-providers`、`GET/PUT/DELETE /admin/api/oauth-providers/{code}`、`POST .../toggle` |
| [api_access.py](api_access.py) | `GET /admin/api/access/pages`、`PUT /admin/api/access/pages/{page_code}` |
| [api_access_components.py](api_access_components.py) | `GET /admin/api/access/components`、`PUT /admin/api/access/components/{page_code}/{component_code}` |
| [api_access_roles.py](api_access_roles.py) · [api_access_roles_write.py](api_access_roles_write.py) | `GET/POST /admin/api/access/roles`、`PUT/DELETE /admin/api/access/roles/{role_code}`、`PUT .../inheritance` |
| [api_access_mappings.py](api_access_mappings.py) | `GET/POST /admin/api/access/mappings`、`PUT/DELETE /admin/api/access/mappings/{mapping_id}` |
| [api_platform_admins.py](api_platform_admins.py) | `GET/POST /admin/api/platform-admins`、`DELETE .../{account_id}`、`POST .../reset-password`（仅 owner） |
| [api_preferences.py](api_preferences.py) | `GET/PUT /admin/api/preferences`（主题 / 色温 / 密度，白名单之外 400） |
| [api_audit.py](api_audit.py) | `GET /admin/api/audit`（工具审计查询） |
| [api_undo.py](api_undo.py) | `POST /admin/api/undo/{entry_id}`（撤销删除，按**资源类型**判权） |
| [auth.py](auth.py) | 认证动作：`GET /admin/api/login-providers`、`POST /admin/login/super-admin`、`POST /admin/login/oauth/{provider_code}`、`GET /admin/auth/oauth/{provider_code}/callback`、`POST /admin/logout`、`GET /admin/health` |
| [auth_password.py](auth_password.py) | `POST /admin/super-admin/forgot-password`（忘记密码，重置邮件/短信） |
| [admin_ui.py](admin_ui.py) | **静态分发（必须最后注册）**：`GET /admin`、`GET /admin/{path:path}` —— 预渲染页面、`_app/**` 资源、`200.html` 回退页；带扩展名找不到即 404、后端前缀回 JSON 404、目录穿越拒绝 |

## 相关文档

- [services/admin_web/README.md](../README.md)：身份链、安全约束与测试
- [services/admin_ui/README.md](../../admin_ui/README.md)：消费这些 API 的 SvelteKit 前端
- [V4.10：后台前端迁移到 SvelteKit](../../../app/design/v4.10-sveltekit-admin-ui.md)：管理面 JSON API 契约
- [V4.12：admin-ui 改为 SSG，由 admin-web 同源托管](../../../app/design/v4.12-admin-ui-ssg.md)：静态分发规则与浏览器直连 API