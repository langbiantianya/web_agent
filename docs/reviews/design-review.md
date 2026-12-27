# web_agent 设计缺陷与功能逻辑问题审查

- 审查日期：2026-12-27
- 审查范围：`app/`（主服务 + 运行时）、`services/admin_web/`（管理面）、`services/studio/` + `services/dispatcher/` + `services/sandbox/`（脚本执行边界）、`proto/`（gRPC 契约）
- 对照基准：全量代码（非 diff 审查），以各目录 README / `docs/design/` 里写下的设计意图为「预期行为」基准
- 方法：先摸清模块边界与数据流，再逐模块读实现；每条结论都回到代码里验证过行号与调用关系
- 说明：本文只读不改。未修改任何业务代码；本文档本身是本次唯一新增文件。

---

## 总体判断

**核心运行时是健康的，管理面与数据面不是。**

这个项目的设计成熟度在同类项目里算高的：编排层（`orchestrator` / `run_graph` / `agent_runner`）职责切得干净——LangGraph 只管控制流，事件流与 checkpointer 各管各的，注释里写清了「为什么不那么做」；SSE 的「先订阅后回放 + seq 去重合并」是教科书级的正确实现；工具白名单、敏感内容过滤、租约降级这些边界都想过失败路径。**核心运行时没有发现严重缺陷。**

问题高度集中在另外两处：

1. **权限与隔离存在「两套口径」，而且旧的（正确的那套）在迁移中被丢掉了。**
   管理面从 FastAPI + Ludic 迁到 SvelteKit SSG 后，JSON API 层只继承了「登录校验」和「Origin 校验」，**没有继承读路径上的页面/组件权限判定**（`api_support.authorize`）。同一份代码库里旧层还留着正确实现（`app/api/admin_deps.py` 的 `permission_dependency`），两处并存且行为相反。同类问题还有租户解析（超管在访问控制域能切租户、在资源域被锁死在 default）、布尔解析（同一文件里 `as_bool` 与 `bool()` 并存）、角色继承（Casbin `g` 规则与 Python 硬编码表并存）。**「同一语义两份实现」是这个项目最突出的设计债**——它不是风格问题，每一处都已经造成了可观察的行为错误。

2. **run 的状态机没有终态守卫，跨层的状态写入没有前置校验。**
   `mark_running` / `finish` 都是无条件 `UPDATE ... WHERE id=?`；审批超时扫描、取消接口、恢复执行三条路径各自都能改 run 状态，却都不检查对方的状态。结果是：用户取消掉的 run 会被超时扫描复活成 running；审批的会签机制（`requiredApprovals>1`）在当前权限模型下**结构上不可能达成**，而一个永远 `waiting` 的 run 会把整个会话永久锁死（因为 `WAITING` 被算作活跃 run）。

3. **执行边界（studio/dispatcher）的失败语义不诚实。**
   fast 档（不需要容器）也被 dispatcher 的配额准入绑定，dispatcher 一挂就全线失败；Windows 上超时只杀父进程，孙进程存活；一次性容器没有回收者；`run_code` 的去重键不含代码正文——**同一节点内第二次调用会拿到上一次的 stdout，而且这次调用在审计里查无记录**。

整体健康度：**核心运行时 8/10，管理面与数据面 4/10，执行边界 5/10。** 最值得担心的不是某一行代码写错，而是几个「本该由一层统一收口」的约束（权限判定、状态机、失败语义）散落在多个调用点上，谁都能改，于是谁都能改错。

---

## 严重

### S1. 管理面所有读端点不校验角色权限，角色模型在读侧形同虚设

- **位置**：`services/admin_web/api_support.py:128-137`（`if write:` 块内才有 `can_edit_resource`）；受害端点 `services/admin_web/routes/api_audit.py:70-72`、`services/admin_web/routes/api_agents.py:44-46`
- **问题**：`authorize(..., write=False)` 只做「已登录 + Origin」两步判定，`page_code` / `component_code` 传进来却从不使用。`can_edit_resource`（`services/admin_web/common.py:235-241`）只在写路径被调用。
- **对照（同一代码库里的正确实现）**：
  - 旧 FastAPI 层 `app/api/admin_deps.py:114-136` 的 `permission_dependency(object, action)`，并被 `AgentReadDep` / `WorkflowReadDep` / `SkillReadDep` 等读依赖使用（`app/api/admin_deps.py:139-153`）；
  - 迁移后的 `services/admin_web/routes/api.py:140-144`，dashboard 显式调了 `can_access_page`。
- **触发场景**：超管建一个只含 `agent.read` 的自定义角色并映射到 IdP 组；该管理员登录后 `GET /admin/api/audit` → 200 + 本租户全部工具审计；`GET /admin/api/agents` → 200 + 本租户全部 Agent 配置（含模型、工具绑定）。同一主体的 `GET /admin/api/dashboard` 却正确返回 404。
- **影响**：租户内**角色级的读权限完全失效**。只读审计日志、Agent 提示词配置、模型端点列表、权限目录、OAuth 供应商配置（供应商列表虽不回显 `client_secret`，但回显 `clientId`、端点、claim 映射）等，本应受限的管理面元数据全部对任何已登录管理员开放。
- **建议**：把页面/组件判定提到 `authorize` 里对读写一视同仁（读路径判 `can_access_page`，写路径判 `can_edit_resource`）；或让读端点复用 `admin_deps.permission_dependency` 的口径。关键是**只保留一处判定入口**，不要再让旧层和新层各自实现。

### S2. MySQL 同库部署把管理域表整库授给客户端账号

- **位置**：`app/core/db_grants.py:128-129`（MySQL 分支调用 `_grant_mysql(bind, app_role)`，`tables` 参数被静默丢弃）、`app/core/db_grants.py:155-176`（库级 `GRANT SELECT,INSERT,UPDATE,DELETE ON \`db\`.*`）；撤销侧 `app/core/db_separation.py:354-361`（MySQL 分支只逐表 `REVOKE`）
- **问题**：调用方算好的「本次新建表的差集」在 MySQL 上完全失效，改成整库授权。而 MySQL 的权限是各层级**并集**，逐表 `REVOKE` 撤不掉已经拿到的库级 `GRANT`。同一模块里 `grant_role_on_tables`（`app/core/db_separation.py:366-389`）明确写着「管理域表一律拒绝授权」——但 MySQL 分支的库级授权早已把那些表给出去了。
- **触发场景**：MySQL + 同库双账号部署启动 admin 容器 → 客户端账号立即获得 `super_admin_account`（口令摘要）、`super_admin_password_reset`、`admin_user`、`admin_session`、`casbin_rule` 的读权限——这些正是 `app/core/db_separation.py:36-43` 里声明「客户端零权限」的表。
- **影响**：客户端容器一旦被攻破即可离线爆破超级管理员口令摘要；`CLIENT_READONLY_TABLES`（oauth_provider 只读）的意图一并失效。PG 部署测不出这个问题，所以它能长期存活。
- **建议**：`_grant_mysql` 接受并使用 `tables`，按表授权；或在 MySQL 分支改为「先 `REVOKE` 库级、再按表 `GRANT` 精确集合」。另需确认 MySQL 分支有没有「防复发」的撤销入口（`revoke_default_privileges` 在 MySQL 上是否直接返回 False——**疑似 / 需确认**）。

### S3. run 终态无守卫：被取消的 run 会被审批超时扫描复活成 running

- **位置**：`app/repo/run_repo.py:97-102`（`mark_running`：`UPDATE run SET status='running' WHERE id=?`，无 status 条件）、`app/repo/run_repo.py:118-127`（`finish` 同样无 status 条件）；取消侧 `app/api/routes/run.py:97-109`；超时扫描侧 `app/core/approval_timeout.py:32-58`；恢复侧 `app/core/orchestrator.py:489-491`
- **问题**：三条路径各自改 run 状态，谁都不检查对方的状态：
  1. run 停在审批节点时，`Orchestrator._pause`（`app/core/orchestrator.py:337-404`）会 `hub.finalize(run_id)`——**摘掉进程内状态并释放归属租约**，于是 `hub.is_active_anywhere()` 变 False；
  2. 用户点「停止」→ `app/api/routes/run.py:100-109` 判定「本实例没有这个 run 了」→ 直接 `run_repo.finish(..., CANCELLED, ...)`，run 变终态；
  3. 之后审批到期 → `expire_due_approvals` **不检查 run 状态**就 `spawn_resume` → `Orchestrator.resume` → `_resume_graph` → `run_repo_mark_running` → run 从 `cancelled` 被改回 `running`，继续烧 token。
- **触发场景**：审批节点等人工决策 → 用户点停止 → 稍后审批到期（默认 `approval_timeout=86400` 秒，到点后巡检每 30 秒扫一次）。
- **影响**：取消被静默吞掉；`run_repo.get_active_by_conversation`（`app/repo/run_repo.py:72-88`）把 `WAITING`/`RUNNING` 都算活跃，恢复后的 run 与用户新发的消息并发写同一会话，消息上下文串。
- **建议**：给状态机加守卫——`mark_running` 改成 `WHERE id=? AND status IN ('pending','waiting')`，`finish` 拒绝覆盖终态，`expire_due_approvals` 在 `spawn_resume` 前校验 run 仍是 `waiting`；取消 waiting run 时同步作废 pending 审批并 `delete_thread`。

### S4. 会签（requiredApprovals>1）在当前权限模型下结构上不可达，会话被永久锁死

- **位置**：`app/api/routes/run.py:194-199`（投票前必须 `run_repo.get_for_user`，只有**会话 owner** 能投）、`app/api/routes/run.py:232`（`decided_by = user.username`）、`app/models/run_approval.py:89-92`（`UniqueConstraint("approval_id", "decided_by")`）、`app/core/workflow_def.py:102`（`requiredApprovals: int = Field(default=1, ge=1, le=20)`）、`app/repo/run_approval_repo.py:105-109`、`app/repo/run_approval_repo.py:163-173`、`app/core/orchestrator.py:366-370`
- **问题**：投票人只能是被授权会话的唯一 owner，而 `(approval_id, decided_by)` 上有唯一约束——**第二个审批人不存在**。`requiredApprovals` 允许配到 20，但永远凑不齐。更糟的是 `approvalTimeoutSec` 默认 0 → `deadline_at` 为 NULL → `list_expired` 要求 `deadline_at.is_not(None)` → **永远不会超时**。
- **触发场景**：审批节点配 `requiredApprovals: 2` → owner 投第一票，状态仍 `pending` → 再投一次撞唯一索引 → `run_approval_repo.decide` 吞掉 `IntegrityError` 返回 `None` → API 回 409「该审批已被决策过」（文案也误导）→ run 永久停在 `waiting`。
- **影响**：因为 `WAITING` 计入活跃 run（`app/repo/run_repo.py:80-87`），该会话此后**每次发消息都 409**，会话被永久锁死；run 也不会被启动恢复回收（`find_stale_running` 只扫 `RUNNING`/`PENDING`）。
- **建议**：二选一——要么引入真正的审批人维度（名单/角色）让会签可达，要么在保存期直接拒绝 `requiredApprovals > 1`（`workflow_def.py:102` 的 `le=20` 是在承诺一个兑现不了的能力）。同时把 409 文案拆成「已被决策」与「同一审批人不可重复投票」两种。

### S5. 撤销删除的归属校验跨身份表碰撞，且完全不校验租户

- **位置**：`services/admin_web/deletion.py:229-230`（`if entry.actor_id != actor_id: raise UndoNotAvailable`）、`services/admin_web/routes/api_undo.py:64`（`actor_id=principal.principal_id`）、`app/core/admin_auth.py:167-175`（OAuth 管理员 `principal_id=admin.id`）、`app/core/admin_auth.py:217-225`（平台超管 `principal_id=account.id`）
- **问题**：`principal_id` 是**两张不同表的自增主键**——`AdminUser.id` 与 `SuperAdminAccount.id`，各自从 1 开始。`AdminPrincipal` 里明明有 `kind` 字段（`app/core/admin_auth.py:42`）可以区分身份链，但撤销时只比裸整数。同时 `undo_deletion` 只比 `actor_id`，**不比对快照 payload 里的 `tenant_id`**。
- **触发场景**：`AdminUser#1`（租户 acme 的租户管理员）与 `SuperAdminAccount#1`（owner）同时存在 → owner 删除租户 beta 的某个 Agent 拿到 `undoId` → acme 的 OAuth 管理员（恰为 `AdminUser#1`，且具备 `agent.write`）POST `/admin/api/undo/{id}` → `actor_id` 相等即通过 → **租户 beta 的 Agent 被原样复活**。
- **影响**：跨租户数据复活；不同自然人之间共享撤销权。
- **建议**：`actor_id` 带上身份链类型（如 `kind:id`）并落到 `admin_deleted_resource` 的比较里；撤销前比对快照 payload 的 `tenant_id` 与主体租户。

### S6. studio 的 fast 档也被 dispatcher 的配额准入绑架，dispatcher 一挂则全部脚本执行失败

- **位置**：`services/studio/server.py:394-422`
- **问题**：`acquire_quota` 的调用在 `if profile == PROFILE_ISOLATED` 判断**之外**——fast 档（不需要容器运行时）同样要过配额准入；且任何异常都一律 `context.abort(RESOURCE_EXHAUSTED, f"quota_exceeded: {exc}")`，**准入不可用被谎报成配额超限**。
- **触发场景**：studio 启动时 dispatcher 可达，之后 dispatcher 重启 / 网络抖动 → 之后每一次 `Exec`（含 fast 档）都在配额申请处失败。
- **影响**：fast 档 100% 不可用；错误码把「服务不可达」说成「配额超限」，模型被引导去改参数而不是退避。
- **建议**：把「准入」与「执行」解耦——准入组件不可用时 fail-open 到本地限额；错误码区分 `quota_unavailable` 与 `quota_exceeded`。

---

## 重要

### I1. 工具并发上限是「每节点 × 每工具名」，既不是全局也不是 per-agent

- **位置**：`app/core/agent_runner.py:254-260`（信号量在 `AgentRunner.__init__` 里建）、`app/core/orchestrator.py:630-647`（**每个节点新建一个 AgentRunner**）、`app/core/tool_policy.py:14-15`
- **问题**：`_tool_gates` 是 Runner 实例成员，而 Runner 是「一次节点执行」的生命周期。`app/core/README.md:53-54` 写的是「同名工具并发」——读起来是全局口径，实际是节点口径。
- **触发场景**：一个 workflow 的 3 条并行分支调同一个工具，`max_concurrency=4` → 实际并发 12；配 `max_concurrency=1` 也拦不住跨分支的并发。
- **影响**：并发保护的实际强度 = 配置值 × 并行分支数；内置工具与 studio 工具都没有进程级兜底。
- **建议**：把信号量提到进程级注册表，按 `(tenant_id, tool_name)` 索引。

### I2. `skill_resource` 的结果绕过敏感词过滤直接进 prompt

- **位置**：`app/core/tools.py:191-230`（`_skill_resource` 直接 `return text`）
- **对照**：`_skill_read` 调了（`app/core/tools.py:187`）、`_skill_exec` 调了（`:288`）、`_run_code` 调了（`:336`）、MCP 分支调了（`:957`）；而 LLM 边界只筛用户撰写的文本（`app/core/agent_runner.py:591-598`），工具消息不在筛选范围内。
- **触发场景**：技能包 `references/` 下有含敏感词的文档 → Agent 绑了 `skill_resource` → 内容原样回灌给模型。
- **影响**：违反 `app/core/README.md:123`「工具输出回灌前也会经过同一过滤边界」这条写下来的不变量。
- **建议**：`_skill_resource` 返回前补 `_screen_tool_output(text, "skill_resource")`；更稳妥的是把过滤收敛到 `execute_tool` 的统一出口，而不是每个 handler 各写一遍。

### I3. 敏感词分类在工具路径上同步跑，卡住整个事件循环

- **位置**：`app/core/tools.py:360`（`_screen_tool_output` 里直接 `screen_text(text)`）
- **对照**：`app/core/agent_runner.py:604` 用的是 `await asyncio.to_thread(screen_text, text)`，且注释明确写着「同步跑在事件循环里就是**整个 worker 停摆**——同进程所有 SSE 流、心跳、API 请求一起卡住」。同一个分类器、两种跑法。
- **触发场景**：工具返回接近 `tool_result_max_chars`（默认 4000）的文本 → `screen_text` 的字符 n-gram + 逻辑回归在事件循环里同步跑几十毫秒。
- **影响**：并发调用工具时延迟叠加，SSE 吐字与心跳一起被拖慢。
- **建议**：`_screen_tool_output` 改 `asyncio.to_thread`，或把它整体异步化。

### I4. `run_code` 的去重键不含代码正文，第二次调用拿到上一次的 stdout

- **位置**：`app/core/code_exec.py:137`（`request_id = make_request_id(INLINE_SKILL_LABEL, script_name, [])`——**代码正文不在键里**）、`app/core/studio_context.py:92-95`（`raw = run_id|node_id|tool_call_id|skill|script|argv`）、`app/core/agent_runner.py:637`（`tool_call_id = str(tc.get("id") or "")`）、`services/studio/server.py:298-301`（命中直接 return，**不计指标、不写 exec 日志**；exec 日志在 `:654`）
- **问题**：`run_code` 的「脚本」是常量（按语言决定的文件名），`argv` 恒为空，**变量部分（代码正文）完全没有进键**。于是同一节点内先后两次 `run_code` 调用得到同一个 `request_id`。工具调用 id 为空时（部分 OpenAI 兼容端点确实会省略）必然撞上。
- **触发场景**：模型在第 1 轮调 `run_code` 跑一段 Python，第 2 轮再调 `run_code` 跑另一段（同一语言）；上游 LLM 未回 tool call id → 第 2 次命中去重窗口。
- **影响**：模型拿到**上一次调用的 stdout**（错数据），且这次执行在 `studio_exec_total` 指标与 exec 日志里查无记录，审计链断裂。
- **建议**：`tool_call_id` 为空时回退随机 uuid；`run_code` 的 request_id 纳入代码正文哈希；去重命中也要写 exec 日志与指标。

### I5. Windows 上超时只杀父进程，孙进程存活

- **位置**：`services/studio/executor.py:562-603`
- **问题**：`_terminate_tree` 声称「杀掉**整个进程组**」，但 Windows 分支的三条路径都杀不到孙进程：
  - `:575-576` 父进程已退出 → 直接 `return`；
  - `:578-581` Windows 只 `proc.terminate()`（父进程）；
  - `:585-586` 父进程在 2 秒内退出 → `return`，**`taskkill /F /T` 永远走不到**（它在 `:590-596`，只在父进程 2 秒不退时才执行）。
  - `services/studio/reaper.py:44-60` 的兜底扫描只靠 Linux 的 `/proc`，Windows 恒返回 0。
- **触发场景**：脚本 `start /B` 或自己 spawn 子进程后超时——本项目的本地部署正是 Windows。
- **影响**：孙进程继续跑、占内存、持有句柄；容器也不会立刻回收它。
- **建议**：Windows 统一先 `taskkill /F /T` 再考虑杀父；或改用 Job Object 绑定整棵进程树。

### I6. 一次性沙箱容器与宿主 payload 没有回收者，删除失败被静默吞掉

- **位置**：`services/dispatcher/docker_backend.py:436-440`（`container.remove(force=True)` 失败仅 `pass`）、`services/dispatcher/docker_backend.py:250-257`（payload 目录 `0755`、payload 文件 `0644`，写在宿主 bind mount 上）
- **旁证**：全仓检索不到 `containers.list` / `.prune` / `auto_remove`——没有任何启动期清理残留容器的逻辑（`studio.io/owner` 标签只写不读）。
- **触发场景**：dispatcher 被 SIGKILL / 重启；或 `container.remove` 瞬时失败一次。
- **影响**：容器在 Docker 里持续累积占磁盘；payload.json（脚本正文 + stdin + argv）以 0644 落在宿主目录，同宿主任意本地用户可读；dispatcher 重启后不回收旧容器与旧 payload 目录。
- **建议**：启动时按 label 清理残留容器与 `sbx-*` 目录；`remove` 失败要重试并计指标；payload 目录改 0700、文件改 0600。

### I7. 工具超时只取消本地等待，远端副作用照常发生，并发计数同时被释放

- **位置**：`app/core/agent_runner.py:655-688`（`asyncio.wait_for(execute_tool(...), timeout=policy.timeout_sec)`）、`app/core/mcp/manager.py:139`（MCP 请求在 `_serve` 里 `asyncio.create_task(self._handle(session, request))`，与调用方脱钩）
- **问题**：`wait_for` 超时只取消等待方，远端任务继续跑；`async with gate` 随即退出，**信号量被释放**，而远端仍在执行 → 实际并发突破上限。审计却记成 `failure_type="timeout"`，文案告诉模型「已中止本次调用」，而副作用可能稍后落地。
- **触发场景**：MCP 工具写库 / 发外部请求超时；studio 脚本超时。
- **影响**：提示词、审计与事实三者不一致；并发保护在超时路径上失效。
- **建议**：持有远端 task handle 并在超时时真正取消（studio 侧可用 `request_id` 让它终止容器）；文案改成「已放弃等待，远端可能仍在执行」。

### I8. MCP 服务器一次连接失败即被永久标记不可用，能力静默消失且无法自愈

- **位置**：`app/core/mcp/manager.py:118-125`（连接失败 → `on_unavailable` → `mark_unavailable`）、`app/core/mcp/manager.py:326`（`is_available` = `server_code not in self._unavailable`）、`app/core/mcp/manager.py:332-338`（`clear_unavailable` 只在连接成功时触发）、`app/core/mcp/manager.py:494-515`（`close_idle` 只回收空闲连接，**不重探、也不清标记**）、`app/core/tools.py:838-840`（不可用的服务器不展开工具）
- **问题**：形成死锁——工具不可用 → 不展开给模型 → 模型看不见就不调 → 永不触发重连 → 一直不可用。
- **触发场景**：一次网络抖动或 MCP 服务短暂重启。
- **影响**：该 Agent 静默失去这台服务器的全部能力，直到管理员手动「刷新目录」或进程重启；与 `manager.py:23` 「下次调用时重连」的说法不符。
- **建议**：unavailable 标记加 TTL，并由巡检任务定期重探。

### I9. MCP OAuth 刷新失败没有降级路径，refresh_token 失效即永久不可用

- **位置**：`app/core/mcp/oauth.py:75-81`、`:164-172`（`invalid_grant` 直接抛 `McpOAuthError`，被 `app/core/mcp/transport.py:310-315` 转成连接失败）
- **问题**：只要配了 `refresh_token` 就永远走 refresh grant，不回落 `client_credentials`。
- **触发场景**：refresh token 过期或被吊销 → 每次调用都失败 → 服务器被标不可用 → 需要人工改配置。
- **建议**：刷新失败且已配 `client_secret` 时回落 `client_credentials`，并清掉失效的 refresh token 缓存。另：`oauth.py:24-38` 的 `_LOCKS` 永不回收（次要泄漏）。

### I10. `/api/catalog` 与会话入口不做租户过滤

- **位置**：`app/api/routes/catalog.py:17-18`（`agent_repo.list(db, only_enabled=False, limit=500, offset=0)` 没传 `tenant_id`）、`app/repo/agent_repo.py:152-174`（`tenant_id=None` 时不加 WHERE）、`app/api/routes/conversation.py:44`（`agent_repo.get_by_code(db, payload.agent_code)` 同样无租户条件）
- **对照**：`app/api/routes/selfcheck.py:201` 读同一张表时正确传了 `tenant_id=tenant_id`——说明隔离是设计意图，catalog 是漏网。（`workflow` 表本身没有 `tenant_id` 列，所以工作流目录不受影响。）
- **触发场景**：租户 A 的登录用户调 `GET /api/catalog`，看到租户 B 全部 Agent 的 code / name / model；拿到 code 后 `POST /api/conversations {"agent_code": ...}` 建会话，绑定到 B 的 Agent 上。
- **影响**：跨租户信息泄漏 + 跨租户资源绑定。
- **建议**：`catalog.py:18` 补 `tenant_id=user.tenant_id`；`conversation.py:44` 的 `get_by_code` 补租户条件。

### I11. 硬编码的 `ROLE_IMPLICATION` 覆盖运行时可配的角色继承，撤权在下一次登录时复活

- **位置**：`app/core/admin_authz.py:53-56`（`ROLE_IMPLICATION` 硬编码表）、`app/core/admin_authz.py:145-147`（`replace_user_roles` 展开并写成**用户直接持有**的角色）、`services/admin_web/oauth_admin.py:90-95`（每次 OAuth 登录都调它）
- **问题**：角色继承既能通过 API 写成 Casbin `g` 规则，又在 Python 里写死一份蕴含表；登录同步时 `replace_user_roles` 把蕴含结果**额外补写成用户直接持有的角色**（方向永远是放行）。
- **触发场景**：管理员 PUT `/admin/api/access/roles/tenant_admin/inheritance` 传 `{"parents":[]}` 撤掉其继承 → Casbin 已不再经链条给 viewer/operator 权限 → 但该用户下次 OAuth 登录时 `replace_user_roles` 又补上 `role:viewer` / `role:operator` → 撤权完全无效。
- **影响**：页面上做的权限回收在下次登录后自动复活。
- **建议**：只保留一处——删除 `ROLE_IMPLICATION`，继承一律走 Casbin `g` 规则，`replace_user_roles` 只写用户直接持有的角色。

### I12. 平台超级管理员「忘记密码」的冷却限频是死代码

- **位置**：`services/admin_web/accounts.py:292-305`（冷却判定只查 `status == "pending"` 的行）、`services/admin_web/accounts.py:330`（投递失败改 `failed`）、`services/admin_web/accounts.py:343`（成功改 `activated`）
- **问题**：每次重置结束都会把该行改成 `activated` / `failed`，库里不再有 `pending` 行 → 下一次请求必然通过判定。`settings.super_admin_reset_cooldown_seconds`（默认 600 秒）从不生效；`requested_ip_hash` 只记录、不参与限频。
- **触发场景**：匿名攻击者知道超管用户名，连续 POST `/admin/super-admin/forgot-password`。每次调用都生成新随机密码、bump `password_version`、`revoke_super_admin_sessions` → 超管被反复踢下线。
- **影响**：平台超级管理员可被 DoS；邮件/短信通道被滥用。
- **建议**：按「最近一次重置记录的 `requested_at`」判冷却（不按 status），并加 `requested_ip_hash` 滑窗限频。

### I13. 平台超管被锁死在 default 租户，两套租户解析并存且行为相反

- **位置**：`services/admin_web/common.py:206-208`（`tenant_id_of`：超管 `tenant_id` 为 None → 落到 `settings.auth_default_tenant or "default"`）
- **对照**：`services/admin_web/access_api.py:94-100`（超管可指定任意合法租户）、`services/admin_web/access_api.py:156-166`（`available_tenants` 对超管列出全部租户）
- **问题**：访问控制域用「超管可切租户」，资源域用「超管固定 default」，两套语义并存。
- **触发场景**：超管登录后 `GET /admin/api/agents` 只看到 default 租户的 Agent；`DELETE /admin/api/agents/{code}`（目标是租户 acme 的 Agent）→ 404「Agent 不存在」。MCP、技能、OAuth Provider 同理。
- **影响**：超级管理员无法管理非默认租户的资源——不是越权，是功能缺失。
- **建议**：统一到一套租户解析；读端点接受 `tenantId` 查询参数，缺省才是自身租户。

### I14. `PUT /admin/api/access/mappings/{id}` 不是部分更新，漏传字段静默改坏数据

- **位置**：`services/admin_web/routes/api_access_mappings.py:179-189`
- **问题**：`role_code` 与 `enabled` 都被无条件覆盖，没有 `exclude_unset` 语义（对比 `services/admin_web/routes/api_oauth_providers.py:234`、`services/admin_web/routes/api_agents_write.py:166` 都是部分更新）。
- **触发场景**：只想改目标角色，PUT `{"roleCode":"viewer"}` → `enabled` 取不到 → `1 if body.get("enabled") else 0` → **映射被静默停用**；只想停用，PUT `{"enabled":false}` → `role_code` 为空 → `role_exists_for_tenant` 失败 → 400「目标角色在该租户下不存在」，永远无法单独停用。
- **影响**：OAuth 角色映射被无声下线，管理员登录后角色凭空消失且无提示。
- **建议**：按 `exclude_unset` 处理，两个字段都缺省时保持原值。

### I15. 启停端点用真值判断，与同文件里的 `as_bool` 口径互相矛盾（6 处）

- **位置**：`services/admin_web/routes/api_agents_write.py:207`、`services/admin_web/routes/api_llm.py:272`、`services/admin_web/routes/api_mcp_write.py:207`、`services/admin_web/routes/api_tools.py:73`、`services/admin_web/routes/api_workflows.py:293`
- **对照**：`services/admin_web/routes/api_workflows.py:220` 与 `:264-267` —— 同一个文件里明确写着「用 as_bool 而不是 truthiness：JSON 里的 `"false"` / `"0"` 是真值」。
- **触发场景**：POST `/admin/api/agents/{code}/toggle` body `{"enabled":"false"}` → `next_enabled = bool("false")` = True → **Agent 被启用而非停用**；同时 `:208-217` 的 `agent_in_use` 409 守卫因 `not next_enabled` 为假而整段跳过。POST `/admin/api/tools/{name}/toggle` body `{}` → `enabled=False` → 工具被停用。
- **影响**：启停行为与调用方意图相反，且在-use 守卫被绕过。
- **建议**：全部改用 `common.as_bool`，并区分「未传」与「false」。

### I16. 审计与业务写同事务，失败路径的 rollback 把审计记录一起抹掉

- **位置**：`services/admin_web/audit.py:71-72`（只 `flush`，与业务写同事务）、`services/admin_web/routes/api_platform_admins.py:198-205`（先写审计）、`services/admin_web/routes/api_platform_admins.py:217-222`（`IntegrityError` → `await db.rollback()`）
- **触发场景**：删除被引用的超级管理员账号 → `db.delete(account)` 抛 `IntegrityError` → rollback → **「platform_admin.account.delete」这条审计记录不存在**，被拒绝的越权删除在审计里查不到。
- **影响**：安全审计缺失关键失败事件。
- **建议**：审计走独立会话 / 独立事务提交，或在失败路径先单独提交审计再回滚业务。

### I17. 没有 Exception 兜底处理器，500 响应体形状与写下的契约不符

- **位置**：`app/api/error_handlers.py:49-78`（只注册了 `AppError` 与 `RequestValidationError` 两个处理器）
- **问题**：模块开头声明「客户端服务与管理服务**共用同一套错误形状**：`{code, message, data}`」（`app/api/error_handlers.py:2-8`），但任何未捕获异常（`IntegrityError`、`OperationalError`、代码 bug）返回的是 FastAPI 默认的 `{"detail": "Internal Server Error"}`。
- **触发场景**：SQLite 并发写下 `database is locked`——`app/config/db.py:145-158` 明确记录了 `POST /api/conversations/{id}/messages` 会触发；或任何唯一约束冲突。
- **影响**：前端统一错误解析器在 500 上拿不到 code/message；排障时也看不到稳定错误码。
- **建议**：补 `@app.exception_handler(Exception)`，统一输出 `{code:"internal_error", message:"服务内部错误"}`，且不泄漏堆栈。

### I18. 租约续期不校验归属，实例可以抢走活实例的租约

- **位置**：`app/core/lease.py:206-208`（`renew` 先 `expire(key, ttl)`；`expire` 返回 0 时无条件 `set(key, instance_id(), ex=ttl)`）、`app/core/lease.py:148-151`（`claim` 用的是普通 `SET`，不是 `SET NX`）
- **问题**：键若已被别的实例接管，`expire` 续的是**对方的键**，值仍是对方 instance_id，本实例却据此认为自己在管；`expire` 返回 0 时无条件 `set` 可覆盖活着的主人。`claim` 也没有「只有无主时才接管」的语义。
- **触发场景**：实例 A 因 GC 停顿 / Redis 抖动超过 TTL 未续期 → 实例 B 的启动恢复把 run 判为无主并标 error，同时 B claim 成功 → A 的续期循环复活租约，A 继续写事件 → 两个实例同时驱动一条 run。
- **影响**：同 run 双写、事件流交错、状态机错乱。
- **建议**：`renew` 改成 CAS（值等于自己 instance_id 才延长，否则放弃并让出）；`claim` 用 `SET NX` + 显式接管协议。

### I19. 摘要压缩在持有 DB 事务时做 LLM 调用，且水位写回无 CAS

- **位置**：`app/core/orchestrator.py:783-795`（事务开着时调 `compact_if_needed`）、`app/core/context_compaction.py:160`（复用调用方的 `db` 会话）、`app/core/context_compaction.py:182-205`（中间夹着一次完整 LLM 调用；水位写回是裸的读-改-写，无锁无版本号）
- **触发场景**：同一会话两个 run 并发（跨实例或恢复执行）同时压缩 → 后提交者覆盖前者，水位可能**倒退** → 摘要质量回退、重复消耗 token；长会话下 LLM 调用期间事务全程开着 → 连接池被 idle-in-transaction 占满。
- **影响**：长会话记忆错乱；高并发下连接池耗尽拖垮 API。
- **建议**：摘要 LLM 调用移到事务外（取消息 → 关事务 → 调 LLM → 开短事务写回）；水位写回改成条件更新 `WHERE context_summary_upto_id <= :new_upto`。

---

## 次要

### M1. 「同一会话不允许并发两个 run」的守卫不是原子的，SQLite 上更是空操作

- **位置**：`app/repo/conversation_repo.py:94-110`（`with_for_update()`）、`app/api/routes/conversation.py:203-214`（注释称「行锁把『查进行中 run → 建 run』串行化」）
- **问题**：两个层面。① SQLite 方言不渲染 `FOR UPDATE`，行锁是空操作——项目自己在 `app/config/db.py:145-158` 记录了这个端点在 SQLite 上会命中 `database is locked`。② 即使在 MySQL/PG 上，`get_active_by_conversation`（`app/repo/run_repo.py:72-88`）是**非锁定的一致性读**，而请求级会话在 `current_user` 依赖里已经查过库（`app/api/deps.py:41-68` → `app/core/user_auth.py:169-180`），读快照早于并发请求的提交时刻 → 后到的请求看不到对方刚建的 run。
- **影响**：并发发消息时同一会话可能出现两条并行 run，事件流交错、两条 assistant 消息。
- **建议**：把守卫改成条件写（`UPDATE run SET status='running' WHERE id=? AND status='pending'`）或唯一约束，而不是「先查后写」；并把 SQLite 的锁冲突映射成 409 而不是 500。

### M2. studio 退出码 137 / -9 一律判 LIMITED，误伤正常退出的脚本

- **位置**：`services/studio/executor.py:462-474`（`is_sigkilled(exit_code)` → 状态改 `STATUS_LIMITED`、`exit_code` 被抹成 -1）、`services/studio/oom.py:70-79`（`oom_kill` 计数只用于改文案，不参与判定）
- **触发场景**：脚本 `sys.exit(137)` / bash exit 137 / CPU 打满触发 `RLIMIT_CPU`（也是 SIGKILL）。
- **影响**：报成「被资源限制杀掉」，模型无法区分「脚本失败」与「被限流」。
- **建议**：仅当 cgroup 的 `oom_kill` 计数上涨才判 OOM，否则按原 exit_code 报 COMPLETED。

### M3. fast 档不计成本却照样占配额，配额只统计了一半

- **位置**：`services/studio/server.py:615-653`（成本只在 isolated 分支累加，fast 分支 `estimated_cost = 0.0`）、`services/studio/server.py:392-416`（fast 档同样做配额预占）
- **影响**：预算口径不可信；「谁占了多少预算」与「谁花了多少钱」两本账对不上。
- **建议**：预占与结算共用同一个成本函数。

### M4. studio 队列深度判定存在竞态

- **位置**：`services/studio/server.py:171-177`（`self._semaphore.locked()` 的判断在 `self._queue_lock` **之外**）
- **触发场景**：池刚满又刚释放的瞬间。
- **影响**：不忙的池被误判为满，`QueueFullError` 拒掉请求。
- **建议**：把 `locked()` 判断移进同一把锁，或改用统一的「已等待计数」判定。

### M5. `tool_setting` 的停用只在保存期生效，运行期不校验

- **位置**：`services/admin_web/agent_api.py:97-100`、`services/admin_web/agent_override_validation.py:50-53`（保存期校验）；运行期 `app/core/agent_runtime.py:54-56` → `app/core/tools.py:876` 不查 disabled 集合
- **触发场景**：直写库或历史脏数据绕过 API 停用工具。
- **影响**：纵深防御缺口（管理端 UI 路径不可达，因为 `services/admin_web/routes/api_tools.py:77-82` 拒绝停用被引用的工具）。
- **建议**：运行期也过一次 disabled 集合。

### M6. 停用技能的 `skill_resource` / `skill_exec` 仍可读可执行

- **位置**：`app/core/skill_reader.py:89`（`read_skill_body` 检查 `skill.enabled`）对比 `app/core/skill_reader.py:43-49`（`read_skill_resource` 不检查）、`app/core/skill_exec.py:183-186`（同样不检查）
- **触发场景**：管理员停用某技能后，`skill_read` 拒绝，但同技能的资源与脚本照常可取。
- **缓解**：执行侧白名单 `current_skill_codes` 来自 `orchestrator.py:591-764`，只含启用技能，所以正常路径取不到。
- **建议**：三处统一检查 `skill.enabled`。

### M7. MCP OAuth 的锁表永不回收

- **位置**：`app/core/mcp/oauth.py:24-38`（`_LOCKS` 按 key 累积，无淘汰）
- **影响**：长跑进程里缓慢泄漏（每个 MCP 服务器一个条目，量级很小）。
- **建议**：用完即删，或改用有界 LRU。

### M8. 目录接口硬截断 500 条

- **位置**：`app/api/routes/catalog.py:17-18`（`limit=500` 固定且无分页）
- **触发场景**：部署超过 500 个 Agent 时，后面的条目静默消失，用户在目录里选不到。
- **建议**：去掉硬上限或改走游标分页。

### M9. dispatcher 配置校验缺口

- **位置**：`services/dispatcher/config.py:130-153`（`validate()` 不检查 `max_timeout_ms` / `startup_budget_ms > 0`）、`services/dispatcher/server.py:87-92`（`timeout_ms = max(1, min(x, cfg.max_timeout_ms))` 在上限 ≤ 0 时退化为 1ms）
- **影响**：配置写错时表现为「每次都超时」，而不是启动即报错。
- **建议**：启动期补正数校验。

### M10. 取消路径无重试、dispatcher 无幂等键

- **位置**：`services/dispatcher/server.py:290-293`（并发满即 503）、`services/studio/dispatcher_runtime.py:51-96`（无重试）
- **影响**：突发并发直接失败；网络超时后重试可能重复执行——`request_id` 只作 label / 索引，不是幂等键。
- **建议**：明确 `request_id` 是否承担幂等语义，并让取消路径带有限重试。

---

## 按投入产出排序的前 3 件事

**1. 给权限判定收敛出唯一入口（半天，覆盖 S1 + I13）**
`api_support.authorize` 现在对读写两套判定标准，读侧形同虚设；而同一份代码库里旧 FastAPI 层的 `permission_dependency`（`app/api/admin_deps.py:114-136`）就是正确答案，只是迁移时没带走。把「页面可见 / 组件可见 / 写权限」三个概念定义成一条统一判定函数，让所有管理面 JSON API 都走它——顺带把超管的租户解析统一到 `access_api` 那套。一处改动同时关掉一条越权读路径和一处功能缺失。

**2. 给 run 状态机加终态守卫（1~2 天，覆盖 S3 + S4 + M1）**
三个症状同源：`mark_running` / `finish` 是无条件 UPDATE，跨层写状态没有前置校验。具体做法是：① `mark_running` 加 `WHERE status IN ('pending','waiting')`；② `finish` 拒绝覆盖终态；③ `expire_due_approvals` 在 resume 前校验 run 仍是 waiting；④ 取消 waiting run 时作废 pending 审批 + `delete_thread`；⑤ 会签要么给出审批人维度，要么在保存期拒掉 `requiredApprovals > 1`。改动量小，但直接决定「取消到底有没有生效」和「会话会不会被锁死」这两个用户可感知的问题。

**3. 修执行边界的失败语义（2~3 天，覆盖 S6 + I4 + I5 + I6 + I7）**
这一组的共同点是「失败时说的和做的不一致」：配额不可用被说成配额超限、超时被说成已中止但远端还在跑、Windows 超时只杀父进程、容器删失败被静默吞掉、`run_code` 第二次调用拿到上次的 stdout 且查无记录。收益立竿见影——脚本执行从「静默出错」变成「能说清发生了什么」，这是用户最容易感知的一层。优先级排在授权之后，是因为它影响面更广但不涉及数据安全。

**为什么排在后面的**：M1（会话并发守卫）、I11（角色继承双实现）、I14（mappings 非部分更新）、I15（布尔解析）这四条都是「一处改动消掉一个具体错误」的量级，见效快但覆盖面小；适合作为第二波清理，与第 1 条的「消除同一语义两份实现」目标合并做。

---

## 附：本次未发现问题的部分（避免误改）

- **核心编排层**：`Orchestrator` 的收尾阶梯（成功 / 取消 / 异常 / 进程退出四条路径都汇到 `_finish`）、`RunHub` 的 seq 分配与「先落再播」不变式、`SSEStream` 的「先订阅后回放 + seq 去重」、LangGraph 状态 reducer、checkpoint 与事件流的职责切分——逐条读过，未发现缺陷。
- **工具白名单闭环**：未配置工具 → 空白名单（`app/core/agent_runner.py:625`）、禁用工具不进模型清单、伪造调用被 `execute_tool` 拦（`app/core/tools.py:876`）、技能白名单走 contextvar 且在 `finally` 里复位——成立。
- **`apply_agent_overrides` 的浅拷贝**：不会回写原 Agent 对象（SQLAlchemy 2.0 的属性写在副本自身 `__dict__`），「多节点不串配置」成立。
- **SQLAlchemy 会签计数**：`approved_count + 1` 的 SQL 表达式自增，MySQL 左到右求值下三方言语义一致。
- **OIDC / CSRF / SSE ticket**：ticket 确实绑定 user + tenant + run 且流接口二次比对会话身份；OIDC 回调的 state、浏览器绑定、nonce、PKCE、issuer、aud 校验齐全。
- **技能资源读取**：路径是数据库查表的键而非路径解析结果（`app/core/skill_reader.py:1-5`），没有 `resolve()` / 符号链接穿越面。
- **MCP 命名**：`mcp_server.code` 受 `CODE_PATTERN`（小写字母 / 数字 / 连字符）约束，不会与 `__` 分隔符碰撞；`parse_qualified_name` 按首个分隔符切分，往返一致。
