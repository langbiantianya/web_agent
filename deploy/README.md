# 部署

`deploy/` 提供本地 compose 和一体化实验栈。部署前请确认 studio 的零凭据、禁出网、非 root、只读 rootfs 与资源限额。

## 只启动 studio

```bash
docker compose -f deploy/docker-compose.yml up -d --build
```

然后在 `web_agent` 配置：

```dotenv
STUDIO_EXEC_ADDR=127.0.0.1:9000
STUDIO_EXEC_REQUIRED=true
```

## 完整实验栈

[`docker-compose.lab.yml`](docker-compose.lab.yml) 启动 `web_agent`、`studio` 和 `studio-dispatcher`，并把 studio 放入没有默认网关的内部网络：

```bash
cp .env.example .env
# 在 .env 或部署环境中填写 MYSQL_PASSWORD；不要提交该文件
docker compose -f deploy/docker-compose.lab.yml up -d --build
```

实验栈要求 `MYSQL_USER`、`MYSQL_PASSWORD`、`MYSQL_DATABASE` 从环境注入。
`MYSQL_PASSWORD` 为空时 Compose 会直接报错，避免把测试口令写回仓库。
dispatcher 提供 `/health` Docker healthcheck，studio 会等待它 healthy 后再启动；
studio 自身也会在 isolated 启动预算内重试，覆盖慢启动竞态。

完整栈（[`docker-compose.stack.yml`](docker-compose.stack.yml)）里宿主 `8000`
端口归 `web-client`：V4.38 起 client-ui 是 SvelteKit SSG 静态站点（`adapter-static`
预渲染的 HTML 壳 + 带哈希的 `_app` 资源 + `200.html` 回退页），打进 web-client
镜像的 `/app/client_static`，由 `app/api/routes/client_ui.py` 在根路径同源分发；
`/api/*`、`/auth/*` 与 SSE 流同样由这个进程提供。没有独立的 client-ui 容器、
没有 Node 网关，也没有 `ORIGIN` / `CLIENT_ALLOWED_ORIGINS` / `CLIENT_API_BASE_URL`
这类网关配置（详见 [V4.38](../app/design/v4.38-client-ui-ssg-and-sso-idp.md)）。

完整栈还包含一个**只用于测试**的 SSO IdP 容器 `sso-idp`（宿主 `8007`）：OIDC
授权码 + PKCE S256 + RS256/JWKS，固定账户 `user01` / `admin`，口令均为 `666666`，
用来验证 admin 与 client 的 SSO 登录。它需要后端侧 `.env` 配好
`OAUTH_PUBLIC_BASE_URL`、`ADMIN_PUBLIC_BASE_URL`（带 `/admin`）、
`OAUTH_ALLOW_PRIVATE_NETWORKS=true`（内网 HTTP IdP）与 HTTP 测试环境的
`*_SESSION_COOKIE_SECURE=false`，并用 `scripts/install_sso_idp_provider.py`
幂等写入 provider 与 `groups=admin → admin` 映射。生产环境不要部署该服务。

如需在容器内运行 isolated 档，先构建 sandbox 镜像，再启动实验栈。具体环境变量和构建顺序见 compose 文件头部说明。

## 独立管理后台

后台与客户端分开部署，使用不同的 ASGI 入口、Cookie 和容器：

```bash
docker compose -f deploy/docker-compose.admin.yml up -d --build
```

后台只有**一个**容器：

| 容器 | 职责 | 对外 |
| --- | --- | --- |
| `admin-web` | Python 管理端：鉴权、Casbin 判定、审计、管理面 JSON API、认证动作，以及 admin-ui（SvelteKit **SSG**）静态站点的同源分发（**不渲染任何页面**） | `127.0.0.1:8001` |

**对外端口归 `admin-web`**：浏览器地址与反代规则都不用改。反向代理把
`/admin/*` 指向 `8001` 即可——`/admin/`、`/admin/agents`… 是 `services/admin_ui`
在**构建期**预渲染的静态 HTML 壳，`/admin/api/*` 与认证动作
（`/admin/login/super-admin`、`/admin/login/oauth`、`/admin/auth`、
`/admin/super-admin/forgot-password`、`/admin/logout`）由同一个进程提供：
同源同端口，**没有中间网关**（`admin-ui` 不再是独立容器，见
[V4.12](../app/design/v4.12-admin-ui-ssg.md)）。

静态产物打在 `admin-web` 镜像里（`Dockerfile.admin` 的 node 构建段 → `/app/admin_static`，
`ADMIN_UI_DIST_DIR` 指向它）。从源码目录直接跑 admin-web 时不设该变量，默认读
仓库内的 `services/admin_ui/build`；目录不存在时 `/admin/**` 一律 404，API 不受影响。

`admin-web` 启动期会像客户端一样探活一次 studio（`STUDIO_EXEC_ADDR`，V4.23），决定
`skill_exec` / `run_code` 这两样 studio 代码执行工具在「工具配置」页是否上架；探活失败
只记 WARNING、**不阻止管理端启动**（部署问题由客户端的 `STUDIO_EXEC_REQUIRED=true`
暴露）。一体化栈里 `admin-web` 已加 `depends_on: studio (service_healthy)`，避免冷启动
就探活失败；只跑 `docker-compose.admin.yml` 时没有 studio，`STUDIO_EXEC_ADDR` 留空即可。

**回退**：**Python 不再渲染任何前端页面**（V4.10 阶段 E 下线 Ludic 视图层，
画布随后迁进 SvelteKit）。回退方式是按 tag 重建镜像（`v4.10-pre-stage-e` 是
阶段 E 之前的基线）。鉴权与授权始终在 Python 侧，回退不需要迁任何数据。

容器默认限制为 768 MiB、1 CPU、256 PIDs。
上线前需要：

- 运行迁移后首次启动 admin-web；服务会自动创建固定 owner，并在仅该次启动日志中
  输出随机密码。需要通知渠道时可在首次启动前手工运行
  `python -m scripts.bootstrap_superadmin`；
- 配置 `ADMIN_PUBLIC_BASE_URL`、OAuth callback、邮件和短信环境变量；
- OAuth 登录限频按「客户端 IP × 供应商」计数。**如果前面有反向代理**，
  务必确认它会覆盖 `X-Forwarded-For`，再把 `OAUTH_TRUSTED_PROXY_HEADERS=true`
  打开；不打开时服务端只认连接层 IP——同一批用户会被算成同一个 IP 而被误限，
  打开了但代理不覆盖该头则更糟（攻击者可以自己伪造分组键）。详见
  [V4.6 的「登录限频、失败记账与 provider 故障监控」](../app/design/v4.6-user-oauth-conversation.md)；
- 使用 HTTPS 并保持 `ADMIN_SESSION_COOKIE_SECURE=true`；
- 为 admin 与客户端配置独立数据库账号，并用
  `python -m scripts.separate_db_accounts --apply` 把两边的权限域分开
  （客户端账号读不到超级管理员口令摘要等管理域数据）；
- 不在客户端镜像中安装 Ludic、Argon2 管理页或短信 SDK。

## 同库部署：谁跑迁移，谁就是新表的 owner

`DATABASE_URL` 与 `ADMIN_DATABASE_URL` 指向**同一个库**、用**两个账号**时，
有一个坑：PG 的权限是**按表**给的，而**谁跑迁移谁就是新表的 owner**。

管理容器跑迁移时新建的表归管理账号所有，应用账号**一条权限都没有**——
表明明存在，应用侧却报「表不存在 / permission denied」。实测踩到过：
迁移 `0022` 建的 `conversation_owner_event` 就是这么变成应用侧不可用的。

现在的处理（`scripts/admin_entrypoint.py`）：

- **同库**：迁移**前**记下管理账号拥有的表，迁移**后**再记一次，**差集**就是
  「这次新建的表」，**只给这批表**授读写权限（PG 逐表 `GRANT`）；
- **分库**：**不授**。让客户端账号能读管理端的表，正是「分库分账号」要禁止的。

**授权范围必须窄**：管理账号拥有 `super_admin_account`（口令摘要）与
`super_admin_password_reset`（待生效的新口令）。把「我拥有的所有表」授给应用
账号，等于把口令摘要交给客户端账号——部署要求里明写着「客户端不得读取超级
管理员口令摘要」。所以只授**本次迁移新建的表**，其余一律不碰。

补授权只解决「客户端够不着」，不解决「客户端看得太多」。因此迁移之后还会做
一次**权限域分离**：撤掉客户端账号在管理域表上的全部权限（见下面的
「权限域分离」一节）。

另外 `alembic/env.py` 把迁移的 `search_path` 钉在 `public`：PG 默认是
`"$user", public`，个人 schema 排在前面，迁移建出来的新表可能落进**应用根本
不会去看的 schema**——「迁移成功」和「应用能用」必须落在同一个 schema。

**建议**：生产本来就该分库（两个 database、两个账号）。同库只是过渡形态，
上面的处理保证它在过渡期不出事。

## 同源校验：白名单或 Host

管理面写请求（`/admin/api/*` 的 POST/PUT/DELETE）由 `admin-web` 的 `origin_ok`
校验 `Origin` 头。SSG 之后浏览器与 API **同源**（没有中间网关），只有两种模式：

| 模式 | 触发条件 | `admin-web` 怎么判 |
| --- | --- | --- |
| 白名单 | 配了 `AUTH_ALLOWED_ORIGINS` | 只认白名单里的地址 |
| Host | 没配 | 拿 Origin 与自己看到的 `scheme://Host` 比 |

- 同源直连部署**不需要**配置 `AUTH_ALLOWED_ORIGINS`（空 = Host 模式），也**不要**
  往里塞内部地址（如 `http://admin-web:8001`）；
- 浏览器之外的脚本或外部页面要跨源写管理面时，把来源写进 `AUTH_ALLOWED_ORIGINS`；
- 部署排查时可以 `GET /admin/api/origin-policy` 看当前生效的模式
  （`{"mode": "allowlist" | "host", "origins": [...]}`，无需登录、不含用户数据）。
  V4.10 时 admin-ui 网关读它来决定转发哪个 Origin；V4.12 网关没了，只剩排查用途。

客户端验证台同理（V4.38 起 client-ui 也是 SSG、由 web-client 同源托管）：浏览器
直接同源调 `/api/*`，没有网关，`GET /api/auth/origin-policy` 只留作排查用途。
`CLIENT_ALLOWED_ORIGINS` / `CLIENT_API_BASE_URL` / `ORIGIN` 已随网关一起删除，
跨源写请求统一看 `AUTH_ALLOWED_ORIGINS`。

## 生产拓扑：PostgreSQL 单一数据源 + 双账号

管理端与客户端**共用一个 PostgreSQL 库，但用两个不同账号**。这不是「分库」——
分库会让管理端写进去的 Agent / Workflow / 模型配置在客户端读不到，管理界面
等于白做。

| 账号 | 变量 | 权限 | 职责 |
| --- | --- | --- | --- |
| 管理端（`webagent_admin`） | `ADMIN_DATABASE_URL` | 全部权限 | 读写所有表；**由它跑 `alembic upgrade head`** |
| 客户端（`webagent`） | `DATABASE_URL` | **仅客户端域表的 DML**（SELECT/INSERT/UPDATE/DELETE） | 运行期读写业务数据 |

其中两张客户端域表客户端**只读**（`app/core/db_separation.py` 的
`CLIENT_READONLY_TABLES`，只授 `SELECT`）：`oauth_provider`（登录要读供应商配置）
与 `tool_setting`（运行期要读工具停用开关，V4.30）——两张表都只由管理端写。

## 权限域分离：客户端账号读不到管理域表

两边的账号必须**各自独立**。客户端账号只需要业务数据的读写权；后台身份、
Casbin 策略、超级管理员口令摘要这些**管理域**数据，客户端账号一条权限都
不该有——能读 `super_admin_account` 的口令摘要，等于把后台口令交给运行期。

管理域表的判定规则（`app/core/db_separation.py`）：

- 表名以 `admin_` / `super_admin_` 开头；
- 外加 `casbin_rule`、`oauth_role_mapping`、`authz_policy_version`。

执行分离：

```bash
# 只体检：看客户端账号还能读哪些管理域表，不改任何权限
python -m scripts.separate_db_accounts --check

# 执行分离：撤销管理域权限、补齐客户端域权限、收回默认权限
python -m scripts.separate_db_accounts --apply
```

管理容器启动时也会自动做一次（`scripts/admin_entrypoint.py`），所以**升级
之后不必手工执行**；`--check` 用来随时体检。

手工执行时的等价 SQL（**逐表**，不要用 `ON ALL TABLES`）：

```sql
-- 管理账号是表的 owner，撤得掉客户端账号的权限
REVOKE ALL PRIVILEGES ON TABLE public.super_admin_account FROM webagent;
REVOKE ALL PRIVILEGES ON TABLE public.super_admin_password_reset FROM webagent;
REVOKE ALL PRIVILEGES ON TABLE public.admin_user FROM webagent;
-- ... 其余管理域表同理

-- 客户端域表：读写
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.app_user TO webagent;
-- ... 其余客户端域表同理（自增序列也要单独 GRANT）

-- 防复发：以后管理账号新建的表不再自动带上客户端账号的权限
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM webagent;
```

**迁移以管理端为准**：客户端账号没有 DDL 权限，它启动时那次
`alembic upgrade head` 只在库**已经是 head** 时成立（空操作）。升级到含新
迁移的版本时，先让管理端起来把结构迁完，客户端随后自动重试即可。

**表 owner 仍归管理账号**：把客户端域表的 owner 改成客户端账号需要超级管理员
或角色成员关系，属于 DBA 的一次性操作。功能上客户端账号靠显式 `GRANT` 拿到
DML 权限，等价可用。

## 安全要求

- studio 不注入数据库口令、模型 Key、`SECRET_KEY` 或任何 secret。
- studio 默认禁止出网。
- studio 不挂 Docker socket；isolated 调度只发生在 dispatcher。
- 主服务镜像以非 root 运行，凭据只通过环境变量注入，不进入镜像层。
- sandbox 使用一次性容器、只读 rootfs、非 root、无网络和固定资源上限。
- dispatcher 启动时加载自定义 seccomp profile；缺失或非法时 fail-closed。
- 多个 studio 共用 dispatcher 时，全局/技能并发与活动预算在同一准入面生效。
- 生产 PostgreSQL 应按 [PITR 指南](PITR.md) 配置独立 WAL 归档、全量/增量备份和恢复演练。

## 相关文档

- [服务模块总览](../services/README.md)
- [studio 设计](../services/studio/design/README.md)
- [项目文档目录](../README.md)
