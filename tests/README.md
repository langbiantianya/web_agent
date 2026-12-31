# 测试

推荐用固定 Python 3.14 的测试镜像运行全量测试，避免宿主解释器与二进制依赖不匹配。
独立 admin-web 使用的 Ludic 1.x 要求 Python >= 3.14，因此 **admin-web、客户端、
studio、dispatcher、sandbox 五个镜像与本地开发环境统一锁定 Python 3.14**——
依赖链上 `PyYAML`（alembic → Mako →）、`zstandard`（langgraph → langchain-core →
langsmith →）和 `orjson` 这几个包**都没有 cp315 轮子**，3.15 只能源码编译，
而 slim 镜像里没有 C 编译器。解锁条件见
[`docs/design/TODO.md`](../docs/design/TODO.md) 的「Python 3.15 升级」。
五个镜像仍是各自独立的构建：

```bash
docker build -f Dockerfile.test -t webagent/tests:local .
docker run --rm --memory=1200m --cpus=1 \
  -v /var/run/docker.sock:/var/run/docker.sock \
  -v /tmp:/tmp webagent/tests:local
```

`.dockerignore` 排除 `.env`、Git、虚拟环境和测试数据库，测试镜像不会携带真实凭据。
测试库按进程号隔离，默认位于临时目录；`conftest.py` 还会按模块清表，因此单进程
全量测试不会把上一个模块的 Agent/Skill 带入下一次应用启动审计。需要 Redis 的用例
自行建立连接。

如果测试容器通过宿主 Docker socket 启动 sibling 沙箱，`/tmp` 必须按相同绝对路径
挂载。Docker daemon 解析 bind mount 时看的是宿主文件系统；只挂 socket 会让沙箱读不到
测试生成的 `payload.json`，表现为 `sandbox_result_lost`。

需要让整套测试直接跑在 PostgreSQL 上时，先创建一个专用空库，再显式传入
`TEST_DATABASE_URL`。`conftest.py` 只在变量存在时使用该库，不会自动删除外部数据库：

```bash
docker run --rm --network host \
  -e TEST_DATABASE_URL='postgresql+psycopg://webagent:...@127.0.0.1:5432/webagent_test' \
  -e DB_POOL_SIZE=5 -e DB_MAX_OVERFLOW=5 \
  webagent/tests:local
```

也可以把 `TEST_DATABASE_URL` 指到 PgBouncer 事务池。此时应用必须关闭 psycopg
自动 prepared statement（当前 PostgreSQL 连接默认已关闭），PgBouncer 需忽略
`options` 启动参数，并由 PostgreSQL 数据库或角色把 `timezone` 固定为 `UTC`：

```ini
[pgbouncer]
pool_mode = transaction
ignore_startup_parameters = extra_float_digits,options
```

后台 PostgreSQL 用例可以复用标准 `postgres` 容器环境文件。测试脚本只从进程环境
拼装 URL，不输出密码：

```bash
docker run --rm --network postgres-db_default \
  --env-file /docker/postgres/.env \
  -e TEST_DATABASE_NAME=webagent_v47_admin_test \
  -v "$PWD:/app:ro" webagent/tests:v47 \
  sh /app/tests/run_admin_pg.sh
```

空库迁移使用同一组变量，脚本不会回显连接串：

```bash
docker run --rm --network postgres-db_default \
  --env-file /docker/postgres/.env \
  -e TEST_DATABASE_NAME=webagent_v47_migration_test \
  -v "$PWD:/app:ro" webagent/tests:v47 \
  sh /app/tests/run_migrations_pg.sh
```

客户端管理 API 的 Session/Casbin 专项使用同一隔离库：

```bash
docker run --rm --network postgres-db_default \
  --env-file /docker/postgres/.env \
  -e TEST_DATABASE_NAME=webagent_v47_client_admin_test \
  -v "$PWD:/app:ro" -w /app webagent/tests:v47 \
  sh /app/tests/run_client_admin_pg.sh
```

2026-11-05 在 PostgreSQL 18.6 + PgBouncer 1.18 上运行全量测试，结果为
`739 passed, 19 skipped`；19 个默认跳过项是需要显式 Redis 地址的真实 Redis 用例。

2026-11-06 在 PostgreSQL 18.6、真实 Redis 与真实 Docker socket 上运行当前全量
测试，结果为 `778 passed`，无跳过、无失败。低配测试机使用
`DB_POOL_SIZE=5 DB_MAX_OVERFLOW=5`；未调大 PostgreSQL 默认连接上限。若保持默认
较大连接池，32 并发用例可能耗尽 PostgreSQL 的 100 个连接槽并触发
`remaining connection slots are reserved`。

2026-11-07 在约 1.8 GB 内存测试机上，以 Docker `1 GiB / 1 CPU` 限额运行当前
全量测试，结果为 `785 passed, 21 skipped`。跳过项为未显式提供 Redis 地址的真实
Redis 用例；其余测试使用真实 Docker socket 启动 sibling sandbox。独立后台使用
专用 PostgreSQL 空库从零迁移到 `4e8c2a1d7f90` 后，`tests/test_admin_web.py`
为 `22 passed`；客户端管理 Session/Casbin 隔离专项为 `5 passed`。

## 测试层次

| 层次 | 代表目录/文件 | 验证内容 |
| --- | --- | --- |
| 单元 | `test_expr.py`、`test_workflow_def.py`、`test_tools.py` | 表达式、DAG 校验和工具协议 |
| 数据与并发 | `test_db_concurrency.py`、`test_event_writer.py`、`test_sse_resume.py` | seq、批量落库、回放和续传 |
| 多实例 | `test_redis.py`、`test_orchestrator_resilience.py` | Pub/Sub、Stream、租约、取消和降级 |
| API 端到端 | `test_api_e2e.py`、`test_approval_e2e.py` | 真实 uvicorn、假模型、SSE 和审批恢复 |
| 独立后台 | `test_admin_web.py`、`test_api_admin_auth.py` | OAuth/平台 Session、Casbin、页面组件权限、管理面 JSON API 和旧 API Key 退役 |
| 静态站点 / SSO | `test_admin_static_ui.py`、`test_client_static_ui.py`、`test_sso_idp.py` | admin-ui / client-ui 的 SSG 静态分发契约（回退页、缓存、后端前缀、目录穿越）与测试用 SSO IdP 的 OIDC 授权码 + PKCE 全链路 |
| Skill/MCP | `test_skill_*.py`、`test_mcp_*.py` | 技能注入、资源读取、MCP 传输和工具调用 |
| studio | `test_studio_*.py` | gRPC、超时、OOM、指标、启动检查和故障注入 |
| 沙箱 | `test_sandbox_*.py`、`test_dispatcher*.py` | 控制帧、固定模板、HTTP 调度和隔离档 |
| 管理端结构守卫（纯文本） | `test_admin_ui_safety_guards.py` | admin-ui 的破坏性操作接 `askConfirm`、带破坏性 action 的表单必须有 `onSubmit` 拦截（不许纯静态提交）、无原生 `confirm(`、根布局挂三宿主、录入表单接 `trackFormDirty`；破坏性动作按正则识别（`?/delete`、`?/archive`、`?/reset`、`?/remove`、`?/revoke` 单双引号，及 `deleteXxx(`/`archiveXxx(`/`removeRole` 等）（新增页面违反约定会在这里失败） |
| 调用点回归护栏 | `test_admin_agents_call_sites.py` | 静态解析 + 反射核对管理端签名改动没漏调调用点（不导入管理端 app，绕开历史导入问题） |
| 上线预检 | `test_tenant_preflight.py` | `scripts.tenant_preflight` 的判定与退出码（V4.24 删租户迁移前置） |

`tests/fake_llm.py` 提供真实 HTTP 的 OpenAI 兼容假模型，用于覆盖完整网络栈。涉及模型参数选择的用例应模拟真模型可能犯的错误，避免测试假设代替产品行为。

## 文档与契约检查

```bash
python scripts/check_docstrings.py
python scripts/check_proto_contract.py
pytest -q tests/test_proto_contract.py
```

## 前端与画布脚本的测试

`pytest` 只覆盖 Python 侧。两个 SvelteKit 工程与画布脚本另有自己的用例，命令见
[测试文档索引](../docs/testing/README.md)：

```bash
# services/admin_ui
npm test          # vitest：paths / i18n / llm 模型与预设 / 路由处理函数 / DOM 契约 / 权限树 / 草稿隔离 / toast / confirm / 脏状态
npm run check     # svelte-check

# services/client_ui
npm test          # vitest（SSG 后 Node 侧无单测，passWithNoTests）
npm run check
npm run build     # adapter-static → build/（index.html / 200.html / _app）

# 根目录：画布脚本
node --test tests/js/workflow-editor.test.mjs tests/js/workflow-editor-core.test.mjs
```

## 相关文档

- [测试文档索引](../docs/testing/README.md)
- [端到端验收手册](../scripts/e2e-agent-skill-mcp-workflow.md)（26 条：MiniMax × 智能体 × 技能 × MCP × studio × 工作流）
- [脚本说明](../scripts/README.md)
- [proto 契约](../proto/README.md)
- [性能测试](../scripts/PERFORMANCE.md)
