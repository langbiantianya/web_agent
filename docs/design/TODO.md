# 设计 TODO

本页**只保留当前仍未交付的工作**。已完成能力、替换关系与验证记录见
[设计总目录](README.md) 和各版本页；**已经做完并从本页移走的条目**归档在
[docs/archive/completed/](../archive/completed/README.md)——去那里找历史记录，
不要在这里继续勾选。

优先级：`P0` 阻断生产采用，`P1` 重要缺口，`P2` 体验与扩展。

截至 V4.17 设计，OAuth/OIDC 主链路、独立 admin-web 业务页、workflow 可视化编排器
与 Agent JSON 输出契约已经落地，旧管理员 API Key 管理栈已退役；后台前端迁移到
SvelteKit（A–E + 收尾）与客户端验证台迁移**均已完成**，Python 不再渲染任何页面；
V4.12 又把 admin-ui 改成 SSG 静态站点（由 admin-web 同源托管、浏览器直连
`/admin/api/*`、校验全部归后端）；V4.14 完成智能体绑定编排工作流与页面权限树；
V4.15 完成节点级 `agentOverrides`、技能渐进披露（`skill_read`）与会话滚动摘要；
V4.16 增加常用工作流模板；V4.17 完成 JSON Schema 服务端校验与上游 JSON 字段寻址；
存量会话归属已收紧为必填并配好留痕与迁移工具；客户端账号与管理账号的**权限域
分离**已落地。尚未完成的 **P1** 只剩一项：真实 IdP 联调（限频、过期 attempt 清理、
provider 故障监控与健康面板的基础能力已落地）；其余均为 P2，涵盖成本账本、
容器预热、MCP 能力边界与构建依赖。

## 后台前端迁移（SvelteKit）

迁移本身（A–E 阶段、收尾与客户端验证台迁移）已经全部完成，过程记录归档在
[sveltekit-admin-ui-migration.md](../archive/completed/sveltekit-admin-ui-migration.md)，
设计见 [V4.10](../../app/design/v4.10-sveltekit-admin-ui.md)；V4.12 的 SSG 改造见
[V4.12](../../app/design/v4.12-admin-ui-ssg.md)。阶段 1「P0 安全网」（确认框 /
成功 toast / 脏状态守卫 / 撤销常驻 toast / 权限页草稿隔离 / 结构守卫）已随
2026-12-28 落地，用法见 [admin-ui README「安全网」](../../services/admin_ui/README.md)；
验收评审发现的遗留记在下面，这一块剩这些待办：

- [ ] **P2：页面级 Playwright 覆盖补全**
  阶段 B/C 的每页一条用例目前是**手工浏览器实测**，还没有固化成 Playwright
  用例。长尾的表单项（模型配置探测、OAuth provider、审计筛选）需要单独的
  用例。安全网的交互同样只有纯逻辑单测、没有浏览器级验证：删除 → 撤销
  成功/失败（错误 toast）、脏表单/脏画布离开确认、Esc 取消、连续两次删除的
  确认队列——固化用例时优先补这几条。

- [ ] **P1：脏状态标记的已知盲区**
  阶段 1 评审确认了三处 `trackFormDirty`/`setDirtyProbe` 覆盖不到的路径：
  ① 画布页 `workflows/[code]` 底部保存小表单的 name/description/enabled 改动
  不置 `state.dirty`（只改名离开不会确认）；② `llm` 页探测后自动填入
  `model`（bind:value 程序赋值不派发事件）不标脏；③ 编辑表单有草稿时点行内
  启停/删除，成功分支 `setDirty(false)` 会静默丢弃编辑区未保存改动（需要提示
  或保护草稿）。

- [ ] **P2：「未保存」可见标识**
  设计规格 §6.6 的「脏状态可见」未落地：页面没有任何未保存徽标，只有离开时
  才弹确认。加一个读 `isDirty()` 的轻量徽标即可。

- [ ] **P2：结构守卫的漏报面收紧**
  `tests/test_admin_ui_safety_guards.py` 按字面量识别（`action="?/delete"` 等、
  `removeRole`/`deleteMapping` 函数名）：单引号写法、改名（如 `onDeleteRole`）、
  纯 JS onclick 的新破坏性动作会静默跳过；且只断言「整页有 `askConfirm(`」。
  可扩关键字集合（delete/archive/reset/remove/revoke）并逐表单核对。
  另有死键待清理：`common.undoHint` 已无引用（撤销条改成常驻 toast 后遗留）。

- [ ] **P2：管理面 API 的错误文案要改成「机器码 + 前端词典」**
  Python 侧的校验失败目前直接返回**中文文案**（如「初始 Agent 不存在或已停用」
  「存在未知权限」），SvelteKit 前端原样显示。结果是默认英文界面里中英
  混排，切换语言对错误提示无效。同一段文案还在页面顶部横幅和字段下方**重复
  出现两次**。
  修法：`ApiError` 返回稳定的错误码（如 `agent_not_enabled`、
  `unknown_permission`）与字段级码（`field_errors: {agentCode: "agent_not_enabled"}`），
  文案交给前端词典按当前语言渲染；确实无法枚举的兜底文案再留在服务端，但要走
  `detail` 字段而不是 `message`，避免和机器码混用。**这条只影响文案，不动鉴权判定。**

## 隔离执行与成本

- [ ] **P2：预启动 sandbox 容器池**
  当前启动期已检查并拉取镜像，消除首个请求的镜像拉取成本；尚未预先创建容器。
  若继续优化冷启动，需要为每个预热容器预分配 payload 挂载、设置回收租约，并验证
  长时间空闲容器的安全与内存成本。

- [ ] **P2：多 dispatcher 之间共享配额和预算**
  当前全局/技能租约在一个共享 dispatcher 内跨多个 studio 实例生效。多个独立
  dispatcher 之间尚未共享状态；拆分 dispatcher 前必须把准入状态迁到共享存储，
  否则不能宣称全局一致。`services/dispatcher/quota.py` 明确假设 dispatcher 是唯一
  共享控制面，这个假设在多 dispatcher 部署下不成立。

- [ ] **P2：累计计费账本**
  当前按真实 CPU 秒、内存峰值和启动耗时计算“活动请求成本”，用于准入和运行观测；
  尚未把每次消耗持久化为可对账的累计账单，也未接入云厂商价格目录。全仓目前没有
  billing/ledger 相关表或模块。

- [ ] **P2：token 成本统计**
  `run` 表没有 usage / token 列，模型用量只随 done 事件短暂存在，没有可对账的
  累计口径。要核算「某个工作流 / 某个技能花了多少 token」，需要先定用量来源（哪些端点
  返回 usage、哪些不返回）与缺口的估算口径，再谈成本换算。

## 用户身份与会话

- [ ] **P1：OAuth 生产加固与真实 IdP 联调**
  [V4.6 方案](../../app/design/v4.6-user-oauth-conversation.md) 中的 OIDC、PKCE、
  HttpOnly 服务端会话、CSRF、供应商管理和 conversation owner 隔离已经实现，
  并已通过专用 PostgreSQL 测试库验证。
  动态供应商配置（管理员配置一个或多个 provider，不写死）已在专用测试部署上对一个
  真实 OIDC IdP 完成端到端联调：admin 新建第二个 provider 后，客户端 `/api/auth/providers`
  与 admin 登录页按 `client_login_enabled` / `admin_login_enabled` 正确分流，新 provider
  的 authorization-code 登录成功；同时修复了 endpoint 字段无法清空和 `scopes: null`
  导致管理接口 500 的两个缺陷，并补充回归测试。
  上线前仍需用实际部署的 IdP 完成浏览器联调。
  三项加固中的**两项已完成**（V4.10）：
  - [x] **start/callback 限频**（已完成）：新增 `app/core/oauth_login_guard.py`，
    按「客户端 IP × 供应商」计数，两道闸：start 闸限制登录事务的拉起频率
    （超限 429），callback 闸限制失败次数（超限改用 `rate_limited` 错误码跳转）。
    分组键是**掺了 SECRET_KEY 的 IP 哈希**，库里不存明文 IP；默认**不信任**
    `X-Forwarded-For`（这个头由客户端自由填写，认它等于让攻击者自选分组键），
    需要可信反代时用 `OAUTH_TRUSTED_PROXY_HEADERS=true` 打开。
  - [x] **过期 `oauth_login_attempt` 周期清理**（已完成）：`oauth_attempt_retention_days`
    到期的事务由后台任务批量删除（`app/main.py` 生命周期内启动/停止）。这张表
    同时是限频的计数来源，不清理就会一直涨。
  - [x] **provider 故障监控**（已完成基础能力）：每次失败把**稳定错误码**写回
    那一行事务（`failure_code` / `failed_at`），后台巡检按窗口统计每个供应商的
    失败率与主因，超阈值打 WARNING，运维从日志就能看出是哪个 IdP 在坏。
    **仍缺**：管理后台里的一张 provider 健康面板（当前只有日志，没有界面）。
  - [ ] **真实 IdP 浏览器联调**（未完成）：需要用实际部署的 IdP 走一遍
    start → callback → 会话，并验证
    限频在真实反代后面的分组键是否正确（取决于 `OAUTH_TRUSTED_PROXY_HEADERS`
    与反代是否覆盖 `X-Forwarded-For`）。

## 智能体编排

- [ ] **P2：子智能体委派 / handoff**
  当前一个节点只能跑一个 Agent；现代智能体常用「主 Agent 把子任务委派给专用
  子 Agent」。需要先定义递归深度上限、共享/独立上下文、子 Agent 预算与工具审计
  口径，不能在循环里无限递归。

- [ ] **P2：跨会话长期记忆**
  V4.15 只做了**会话内**滚动摘要（`conversation.context_summary`）；跨会话的用户
  偏好、事实与经验记忆还需要检索、写入时机、用户同意与删除接口，不能把会话摘要
  直接当长期画像。

- [ ] **P2：节点级输出 guardrails**
  当前输出侧已有 JSON 解析、Schema 校验与会话级敏感词兜底；节点级规则（禁止词、格式/
  长度/字段约束、失败重试或人工接管）尚未实现。

- [ ] **P2：智能体入口的对话级元数据**
  按 `agent_code` 建的会话目前只记 `workflow_id`，不记「是从哪个智能体进来的」。
  想按智能体维度统计会话/用量，需要给 `conversation` 加一列入口来源（并处理
  智能体改绑编排后历史会话归属哪个智能体的问题）。

## MCP

- [ ] **P2：MCP authorization-code 用户委托**
  当前已完成 OAuth `client_credentials` 机器身份、refresh token、加密缓存和撤销。
  需要用户同意页与浏览器回调的 MCP 服务仍不可用，后续应接独立 OAuth 前端。

- [ ] **P2：MCP 跨实例在线状态**
  当前在线状态明确是 `online_scope=instance`，不是集群共识。若控制台要求跨实例统一展示，
  需要引入共享健康状态与过期租约。

## 审计与归档

- [ ] **P2：超大工具结果对象存储归档**
  工具审计结果默认最多保存 64K 字符。需要无限归档时，应接对象存储，并补齐签名下载、
  生命周期、访问控制；数据库账本继续只保存可查询摘要。

## 构建与依赖

- [ ] **P2：Python 3.15 升级（当前统一锁定 3.14）**
  **当前口径：全部镜像与本地开发环境统一锁定 Python 3.14**——主服务、admin-web、
  studio、dispatcher、sandbox 与测试镜像都是 3.14，不再混版本。这不是保守，
  是当前唯一能装上的版本：依赖链上三个「没有 cp315 轮子」的二进制包会把 3.15
  顶回源码编译，而 slim 镜像里没有 C 编译器。

  | 包 | 谁引入 | 症状 |
  | --- | --- | --- |
  | `zstandard` | `langgraph` → `langchain-core` → `langsmith` | **任何版本都没有 cp315 轮子**，只能源码编译（要 C 编译器） |
  | `orjson` | `langgraph-checkpoint-redis` / `langgraph-sdk` | 最新版最高 cp314，3.15 上退回源码编译 |
  | `PyYAML` | `alembic` → `Mako` → `PyYAML` | 最新版最高 cp314；admin-web 也被这条链卡住 |

  3.15 解释器上实测：`pip install pyyaml` 直接 `Failed to build pyyaml`；把
  `--ignore-requires-python` 开到全局更糟——pip 会挑到没有 cp315 轮子的版本再
  回退源码编译（zstandard 即如此），所以不能靠这个开关绕过。

  另外两条独立的障碍：`langsmith` 从 0.3.45 起依赖 `zstandard`，而
  `langchain-core` 1.7.0 起要求 `langsmith>=0.14.9`，绕开只能给编排引擎降依赖
  （langchain-core 降到 1.6.0 + langsmith 钉到 0.9.x），风险大于收益；
  `grpcio` 侧只有 1.85.1 提供 cp315 轮子，而它在无 AVX 的 x86_64 小主机
  （`100.114.77.27`）上有 import 即段错误（退出 139）的记录。

  **解锁条件**（四条都满足才动版本号）：
  1. `zstandard`、`orjson` 与 `PyYAML` 发布 cp315 轮子；
  2. `langgraph-checkpoint-redis` 的 `Requires-Python` 放开到 3.15；
  3. `grpcio` 1.85.1 在无 AVX 主机上的段错误被证实不复现，或上游给出可用的
     旧版 cp315 轮子；
  4. 在真实部署主机上把五个镜像全部重建并跑通 Docker e2e（当前 30 个真实容器
     用例只能在有 Docker 的环境跑）。

- [ ] **P2：把「解释器升级」写进开发环境的固定流程**
  本机之前踩过的坑：`.venv` 是用 scoop 的 `python`（指向 `current` 软链）建的，
  scoop 把 `current` 切到 3.15.2 之后，venv 里的解释器被拽着升到 3.15，而
  site-packages 里还是 3.14 ABI 的 `.pyd`，报 `DLL load failed` / `DLL 初始化例程失败`，
  根因完全看不出。当前已在 `app/README.md` 写明「用带版本号的解释器路径建 venv」，
  但还需要一条可执行的检查（例如 CI 里比对 `pyvenv.cfg` 的 `version` 与
  `sys.version`），避免同类问题再次以「依赖坏了」的形式出现。

## 归档

已完成的 TODO 条目不再留在本页，按主题归档在 [docs/archive/completed/](../archive/completed/README.md)：

- [后台前端迁移到 SvelteKit（V4.10）](../archive/completed/sveltekit-admin-ui-migration.md)
- [用户身份、会话归属与账号独立（V4.6 / V4.11）](../archive/completed/account-and-conversation.md)
- [平台与工具链（Python 3.14 锁定、Workflow 可视化编排）](../archive/completed/tooling-and-platform.md)
