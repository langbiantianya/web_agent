"""管理面遗留 API（V4.11）。

这里是从**客户端服务**搬过来的管理面 JSON API：Agent / Workflow / LLM 端点 /
MCP / Skill / 工具审计 / 登录供应商（退役入口）。路径与之前完全一致
（``/api/agents``、``/api/skills`` …），由 :mod:`services.admin_web.api_app` 挂到
管理容器上。

## 为什么搬

这些接口要读后台身份与授权表（``admin_user`` / ``admin_session`` /
``casbin_rule`` / ``oauth_role_mapping`` / ``authz_policy_version``）。只要它们
还挂在客户端服务上，客户端的**数据库账号**就必须保留这些表的权限——客户端
账号能读到后台身份数据，两边就不独立了。

搬过来之后：

- 客户端容器只剩终端用户侧的路由，数据库账号可以彻底收回管理域表权限；
- 管理容器同时提供 ``/admin/api/*``（SvelteKit 用）与 ``/api/*``（这批历史
  路径，向后兼容）。

## 会话

路由代码一行没改，连接身份换了：``services.admin_web.api_app`` 把
``app.api.deps.get_db`` 覆盖成管理账号的会话。
"""
