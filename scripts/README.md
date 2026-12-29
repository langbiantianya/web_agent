# 开发与运维脚本

`scripts/` 存放演示数据、压测、敏感内容模型训练、proto 生成和文档一致性检查脚本。

`smoke_runtime.py` 用于对已启动服务做低并发真实链路验收：数据库中的 LLM 接口
优先级切换、已发布 Skill 与资源、真实 stdio MCP、以及 MiniMax OpenAI 兼容
接口。凭据只从环境变量读取，不会打印到结果中。

## 数据与启动

```bash
python -m scripts.seed
```

`seed.py` 创建数据库 LLM 接口 `default`、`planner / researcher / writer`
三个 Agent 和 `default_pipeline`。`.env` 只提供首次灌入的接口地址与 Key。

独立后台首次启动会自动创建固定 owner `superAdmin`，并把随机密码只在创建成功的
那一次启动日志中输出。需要预先通过邮件/短信通知时，可以在首次启动前手工运行：

```bash
python -m scripts.bootstrap_superadmin --email ops@example.com --phone +8613800138000
```

手工命令生成密码并通过邮件/短信发送。只有受控本机初始化允许 `--stdout`
一次性输出明文；生产轮换和忘记密码流程不得使用。

## 账号分离：客户端账号与管理账号

生产是**一个库、两个账号**（`DATABASE_URL` / `ADMIN_DATABASE_URL`）。这个工具
把两边的**权限域**分开：客户端账号读不到任何管理域表（后台身份、Casbin 策略、
超级管理员口令摘要等）。

```bash
# 只体检：看客户端账号还能读哪些管理域表，不改任何权限
python -m scripts.separate_db_accounts --check

# 执行分离：撤销管理域权限、补齐客户端域权限、收回默认权限
python -m scripts.separate_db_accounts --apply
```

- 权限操作用**管理账号**的连接（PG 的 `REVOKE` 要求执行者是表的 owner）；
- 两个 URL 指向**不同的库**时什么都不做——分库本来就各自独立；
- 管理容器启动时会自动做一次（`scripts/admin_entrypoint.py`），所以升级之后
  不必手工执行；
- 退出码：`0` 分离彻底，`1` 仍有管理域表可读，`2` 配置不足。

表清单与判定规则见 `app/core/db_separation.py`，背景见
[V4.11 权限域分离](../app/design/v4.11-account-separation.md)。

## 单租户收敛上线：预检（V4.24）

```bash
python -m scripts.tenant_preflight [--allow-missing]
```

迁移 `0031_drop_tenant` **不可逆**，上线前必须先跑这个只读预检（只发 SELECT 与
元数据查询，可在生产库副本上安全运行）：库里存在任何非 default 租户数据、权限
绑定冲突或有目标没查到都会以退出码 `1` 中止迁移；`2` 表示预检本身跑不起来
（缺驱动 / 连不上库）。`--allow-missing` 用于目标表本就不存在的新库。生产是
**一个库、两个账号**，脚本会把客户端域与管理域两张网都扫一遍。
上线顺序硬约束：**预检 → `alembic upgrade head` → 再发新版管理端**
（见 [发布说明：单租户收敛](../docs/design/README.md#发布说明单租户收敛v424)）。

## 会话归属：盘点、显式映射与归档

`conversation.owner_user_id` 已收紧为**必填**（V4.10）：会话的归属者是不可变的
`app_user.id`。升级前遗留的无主会话需要人工确认——证明得了归属的写入目标
用户，证明不了的导出归档。

```bash
# 1) 盘点还有多少无主会话
python -m scripts.conversation_owner_tools audit

# 2) 列出可用作归属目标的用户（拿 user id）
python -m scripts.conversation_owner_tools users

# 3) 按显式映射文件写入归属（先 --dry-run 看一遍）
python -m scripts.conversation_owner_tools assign --map mapping.json --dry-run
python -m scripts.conversation_owner_tools assign --map mapping.json \
    --actor ops --reason "工单 #123"

# 4) 证明不了归属的：导出（含消息正文）后移出在线表
python -m scripts.conversation_owner_tools archive --out archive.json \
    --actor ops --reason "无归属证据" --delete
```

映射文件是一个 JSON 对象 `{"session_id": "user_id"}`。**必须写 user id**：
按 username 自动认领等于把 A 的历史送给 B（username 可改名、可复用）。
文件里没点名的会话一律不动；每次改动都写进 append-only 的
`conversation_owner_event`。

工具跑在**客户端库**这一侧（会话在那儿）：管理端与客户端是两个库，管理端连不上
会话表——也不该连（「分库分账号」就是为了不让管理端账号能读客户端数据）。

## 敏感内容模型

```bash
# 训练并导出模型
python -m scripts.train_sensitive

# 使用自定义语料训练
python -m scripts.train_sensitive --data my_corpus.jsonl --out app/core/sensitive_model.npz

# 评测留出集、训练集、仓库文档和阈值曲线
python -m scripts.eval_sensitive --model app/core/sensitive_model.npz
```

训练语料位于 `sensitive_corpus.py`，从未参与训练的留出语料位于 `sensitive_eval_corpus.py`。模型文件读不出来时主服务会启动失败，不做静默放行。

## 压测

```bash
python scripts/bench.py --label saturated --chunk-delay 0
python scripts/bench.py --label realistic --chunk-delay 0.02
```

压测会创建独立临时数据库和真实 uvicorn 进程，并启动 OpenAI 兼容的假模型。完整结果与容量推算见 [性能报告](PERFORMANCE.md)。

## Proto 与文档检查

```bash
python scripts/gen_proto.py
python scripts/check_proto_contract.py
python scripts/check_docstrings.py
```

- `gen_proto.py` 从唯一 proto 文件生成 Python 桩代码。
- `check_proto_contract.py` 校验 proto 与 V4 主设计、studio V4 设计中的片段逐字一致。
- `check_docstrings.py` 扫描 Python 函数并报告缺失 docstring。

新增函数必须写 docstring。参数、返回值和异常语义较复杂时，使用 Google 风格字段说明。

## 行为差分

```bash
python scripts/diff_workflow_def_behavior.py --base a1bdbc8
```

`diff_workflow_def_behavior.py` 从 base commit 反向重建改造前的 `app/core/workflow_def.py`，
与当前文件在同一进程里分别加载，对 35 个显式用例 + 231 个缺陷组合用例跑校验，
逐字比对 pydantic `ValidationError` 的消息。用于证明「图结构校验从「遇错即抛」
改成「一次收集全部问题」之后，给用户看的中文文案一个字都没变。

## 相关文档

- [端到端验收手册](e2e-agent-skill-mcp-workflow.md)（与 `e2e_agent_skill_mcp_workflow.py` 配套：26 条用例、环境前提与复现步骤）
- [测试说明](../tests/README.md)
- [测试文档索引](../docs/testing/README.md)
- [性能与容量](PERFORMANCE.md)
- [proto 契约](../proto/README.md)
