"""设计审查第三批（M1–M10 次要问题）的回归测试。

覆盖：

- M1：会话并发守卫原子化（条件 UPDATE 占位）与终态释放 —— 端到端用例在
  ``tests/test_api_e2e.py::test_conversation_guard_is_atomic_even_with_stale_active_read``；
  迁移 0030 的列一致性由 ``tests/test_migrations.py`` 覆盖；
- M2：退出码 137/-9 仅在 cgroup ``oom_kill`` 上涨时判 ``LIMITED`` —— 用例在
  ``tests/test_studio_oom.py``；
- M3：fast 档不预占共享配额、结算成本恒 0，预占与结算共用同一成本函数；
- M4：studio 队列深度判定与释放竞态；
- M5：工具停用集合在运行期（模型清单展开与执行入口）生效；
- M6：停用技能的资源读取与脚本执行同样被拒；
- M7：MCP OAuth 锁表弱引用回收已由 I9 修复，用例在
  ``tests/test_mcp_oauth.py::test_lock_registry_releases_unused_locks``；
- M8：``/api/catalog`` 支持 limit/offset 与 ``pagination`` 截断元信息 —— 用例在
  ``tests/test_catalog_tenant_isolation.py``；
- M9：dispatcher / studio 配置校验拒绝 ≤0 的时限上限；
- M10：dispatcher 以 ``request_id`` 为幂等键、studio 并发重复请求合并、
  取消路径与 503 有限重试。
"""

from __future__ import annotations

import asyncio
import socket
import uuid

import grpc
import httpx
import pytest

from app.core.skill_reader import read_skill_body, read_skill_resource
from app.core.skill_exec import SkillExecError, exec_skill_script, read_script
from app.core.tools import build_openai_tools, execute_tool
from app.repo.skill_repo import skill_repo
from app.repo.tool_setting_repo import tool_setting_repo
from services.dispatcher.config import DispatcherConfig, DispatcherConfigError
from services.dispatcher.server import DispatcherServer
from services.sandbox.protocol import SandboxResult, SandboxSpec
from services.studio import dispatcher_runtime as runtime_mod
from services.studio.config import StudioConfig, StudioConfigError
from services.studio.dispatcher_runtime import DispatcherRuntime
from services.studio.executor import ExecOutcome
from services.studio.launcher import ExecSpec
from services.studio.server import (
    PROFILE_FAST,
    PROFILE_ISOLATED,
    StudioService,
    _estimated_cost,
    _reservation_cost,
    _ExecutionPool,
    QueueFullError,
)
from webagent.studio.v1 import studio_pb2, studio_pb2_grpc


# ------------------------------------------------------------------ M3 成本口径


def test_fast_profile_cost_is_zero_and_reservation_shares_cost_function():
    """审查 M3：fast 档不预占、不计成本；isolated 预占与结算共用成本函数。"""
    cfg = StudioConfig(
        languages=("python",),
        cpu_second_rate=2.0,
        memory_gib_second_rate=1.0,
        sandbox_start_rate=0.5,
    )
    assert _reservation_cost(cfg, profile=PROFILE_FAST, timeout_ms=1000) == 0.0
    assert (
        _estimated_cost(
            cfg,
            profile=PROFILE_FAST,
            cpu_seconds=1.0,
            memory_gib_seconds=1.0,
            startup_seconds=1.0,
        )
        == 0.0
    )
    assert _reservation_cost(cfg, profile=PROFILE_ISOLATED, timeout_ms=1000) >= 1.0
    settled = _estimated_cost(
        cfg,
        profile=PROFILE_ISOLATED,
        cpu_seconds=0.5,
        memory_gib_seconds=0.25,
        startup_seconds=0.1,
    )
    assert settled == pytest.approx(0.5 * 2.0 + 0.25 * 1.0 + 0.1 * 0.5)


# ------------------------------------------------------------------ M4 队列竞态


async def test_pool_queue_check_is_atomic_with_concurrent_release():
    """审查 M4：池刚满又刚释放时，不能在锁外读到旧的 ``locked()`` 误拒请求。

    手工占住 ``_queue_lock``，让第二个 ``acquire`` 停在锁外/锁上；此时释放并发位
    再放锁。旧实现已在锁外判定 ``locked()==True``，进锁后会按队列满抛
    ``QueueFullError``；新实现进锁后才判定，看到已释放的空位并成功拿到。
    """
    pool = _ExecutionPool(max_concurrency=1, max_queue=0)
    await pool.acquire()
    await pool._queue_lock.acquire()  # noqa: SLF001 - 白盒构造竞态窗口
    try:
        waiter = asyncio.create_task(pool.acquire())
        for _ in range(5):
            await asyncio.sleep(0)
        pool.release()
    finally:
        pool._queue_lock.release()  # noqa: SLF001
    await asyncio.wait_for(waiter, timeout=1.0)  # 不应抛 QueueFullError
    assert pool.waiting == 0
    pool.release()


async def test_pool_rejects_when_queue_really_full():
    """队列确实满时仍然拒绝（修复不能把限额改没了）。"""
    pool = _ExecutionPool(max_concurrency=1, max_queue=1)
    await pool.acquire()
    queued = asyncio.create_task(pool.acquire())
    await asyncio.sleep(0)
    assert pool.waiting == 1
    with pytest.raises(QueueFullError):
        await pool.acquire()
    pool.release()
    await asyncio.wait_for(queued, timeout=1.0)
    pool.release()


# ------------------------------------------------------------------ M5 工具停用


async def test_disabled_tool_is_blocked_both_in_schema_and_execution(db):
    """审查 M5：停用工具运行期不再展开给模型，直调 execute_tool 也被拒。"""
    await tool_setting_repo.set_enabled(db, "calc", False)
    try:
        ok, text = await execute_tool("calc", {"expression": "1 + 1"})
        assert ok is False
        assert "停用" in text

        tools = await build_openai_tools(["calc", "now"])
        names = [tool["function"]["name"] for tool in tools or []]
        assert "calc" not in names
        assert "now" in names
    finally:
        await tool_setting_repo.set_enabled(db, "calc", True)

    # 重新启用后恢复可用（不能把停用写成永久黑名单）。
    ok, text = await execute_tool("calc", {"expression": "1 + 1"})
    assert ok is True
    assert text == "2"


# ------------------------------------------------------------------ M6 停用技能


async def test_disabled_skill_resource_and_exec_are_rejected(db, monkeypatch):
    """审查 M6：停用技能的技能正文、资源与脚本执行三处口径一致。"""
    code = f"disabled_{uuid.uuid4().hex[:8]}"
    sk = await skill_repo.create(
        db,
        code=code,
        name=code,
        description="d",
        body="secret body",
        content_hash="h",
        enabled=0,
    )
    await skill_repo.put_resource(
        db, sk.id, "references/a.md", "内容".encode(), "text/markdown", 1
    )
    await skill_repo.put_resource(
        db, sk.id, "scripts/run.py", "print('hi')".encode(), "text/python", 1
    )

    ok, text = await read_skill_body(db, code, {code}, 4000)
    assert ok is False and "停用" in text

    ok, text = await read_skill_resource(db, code, "references/a.md", {code}, 4000)
    assert ok is False and "停用" in text

    with pytest.raises(SkillExecError) as ei:
        await read_script(db, code, "scripts/run.py", 4000)
    assert "停用" in str(ei.value)

    class _NoCallStudio:
        """如果禁用检查生效，这个假 studio 一次都不该被调用。"""

        async def exec_script(self, **kwargs):  # noqa: ANN003
            raise AssertionError("停用技能不应被送到 studio 执行")

    from app.core import skill_exec as skill_exec_mod

    monkeypatch.setattr(skill_exec_mod, "get_studio_client", lambda: _NoCallStudio())
    ok, text = await exec_skill_script(
        db, skill=code, script="scripts/run.py", allowed_codes={code}
    )
    assert ok is False and "停用" in text


# ------------------------------------------------------------------ M9 配置校验


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_timeout_ms": 0},
        {"max_timeout_ms": -1},
        {"startup_budget_ms": 0},
        {"startup_budget_ms": -5},
        {"max_body_bytes": 0},
        {"max_body_bytes": -1},
    ],
)
def test_dispatcher_config_rejects_non_positive_limits(overrides):
    """审查 M9：dispatcher 的时限上限 ≤0 必须在启动校验就被拒。"""
    params = {
        "images": (("default", "img@sha256:" + "a" * 64),),
        **overrides,
    }
    with pytest.raises(DispatcherConfigError) as ei:
        DispatcherConfig(**params).validate()
    assert "必须大于 0" in str(ei.value)


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_timeout_ms": 0},
        {"max_timeout_ms": -1},
        {"isolated_startup_budget_ms": 0},
        {"isolated_startup_budget_ms": -5},
        {"max_concurrency": 0},
        {"max_queue": -1},
        {"isolated_max_concurrency": 0},
        {"isolated_max_queue": -1},
    ],
)
def test_studio_config_rejects_non_positive_limits(overrides):
    """审查 M9：studio 的时限上限 / 启动预算 ≤0 同理。"""
    with pytest.raises(StudioConfigError) as ei:
        StudioConfig(**overrides).validate()
    msg = str(ei.value)
    assert "必须大于 0" in msg or "不能小于 0" in msg


# ------------------------------------------------------------------ M10 幂等与重试


class _FakeDispatcherBackend:
    """假的沙箱后端：记录调用次数并按需延迟。"""

    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.specs: list[SandboxSpec] = []

    async def run(self, spec: SandboxSpec) -> SandboxResult:
        self.specs.append(spec)
        if self.delay:
            await asyncio.sleep(self.delay)
        return SandboxResult(
            status="completed", exit_code=0, stdout="ok", duration_ms=1
        )

    async def health(self) -> bool:
        return True

    async def close(self) -> None:
        return None

    async def cancel(self, execution_id: str) -> bool:
        return True


async def _start_dispatcher_backend(delay: float = 0.0):
    backend = _FakeDispatcherBackend(delay=delay)
    server = DispatcherServer(
        DispatcherConfig(
            host="127.0.0.1",
            port=0,
            images=(("default", "img:1"),),
            require_digest=False,
            max_inflight=4,
        ),
        backend,
    )
    await server.start()
    client = httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{server.port}", timeout=10
    )
    return server, client, backend


def _exec_payload(request_id: str) -> dict:
    return {
        "skill": "demo",
        "script": "scripts/a.py",
        "language": "python",
        "content": "print(1)",
        "timeout_ms": 1000,
        "image": "default",
        "request_id": request_id,
    }


async def test_dispatcher_dedups_repeated_request_id_sequentially_and_concurrently():
    """审查 M10：同一 request_id 重复提交（串行或并发）不会产生两次执行。"""
    server, client, backend = await _start_dispatcher_backend(delay=0.2)
    try:
        # 并发重复：只应有一次后端执行，两个调用都拿到同一结果。
        first, second = await asyncio.gather(
            client.post("/v1/exec", json=_exec_payload("same-req")),
            client.post("/v1/exec", json=_exec_payload("same-req")),
        )
        assert first.status_code == 200 and second.status_code == 200
        assert first.json()["stdout"] == second.json()["stdout"] == "ok"
        assert len(backend.specs) == 1

        # 顺序重复：命中结果缓存，仍不重复执行。
        again = await client.post("/v1/exec", json=_exec_payload("same-req"))
        assert again.status_code == 200
        assert len(backend.specs) == 1

        # 不同 request_id 照常执行（幂等键不能把正常的新调用吞掉）。
        other = await client.post("/v1/exec", json=_exec_payload("other-req"))
        assert other.status_code == 200
        assert len(backend.specs) == 2
    finally:
        await client.aclose()
        await server.close()


async def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _CountingIsolatedRuntime:
    """计数版 isolated 运行时：验证并发重复请求只触发一次执行。"""

    def __init__(self, delay: float = 0.2) -> None:
        self.delay = delay
        self.calls: list[ExecSpec] = []

    async def run(self, spec: ExecSpec) -> ExecOutcome:
        self.calls.append(spec)
        await asyncio.sleep(self.delay)
        return ExecOutcome(
            status="completed",
            exit_code=0,
            stdout="ok",
            stderr="",
            truncated=False,
            duration_ms=1,
            error="",
            stdout_digest="",
        )

    async def close(self) -> None:
        return None

    async def cancel(self, request_id: str) -> bool:
        return True


async def test_studio_concurrent_duplicate_request_id_runs_once():
    """审查 M10：studio 并发重复 request_id 合并，脚本只跑一次。"""
    runtime = _CountingIsolatedRuntime()
    service = StudioService(
        StudioConfig(
            languages=("python",),
            max_timeout_ms=5000,
            isolated_skill_codes=("iso-skill",),
            isolated_dispatcher_addr="127.0.0.1:1",
        ),
        isolated_runtime=runtime,
    )
    server = grpc.aio.server()
    studio_pb2_grpc.add_StudioServicer_to_server(service, server)
    port = server.add_insecure_port(f"127.0.0.1:{await _free_port()}")
    await server.start()
    channel = grpc.aio.insecure_channel(f"127.0.0.1:{port}")
    stub = studio_pb2_grpc.StudioStub(channel)

    def _request() -> studio_pb2.ExecRequest:
        return studio_pb2.ExecRequest(
            skill="iso-skill",
            script="scripts/run.py",
            language="python",
            content="print('ok')",
            request_id="dup-request",
            profile=studio_pb2.EXEC_PROFILE_ISOLATED,
        )

    async def _call() -> studio_pb2.ExecResponse:
        return await stub.Exec(_request(), timeout=30)

    try:
        first = asyncio.create_task(_call())
        await asyncio.sleep(0.05)
        second = asyncio.create_task(_call())
        r1, r2 = await asyncio.gather(first, second)
        assert r1.status == studio_pb2.EXEC_STATUS_COMPLETED
        assert r2.status == studio_pb2.EXEC_STATUS_COMPLETED
        assert len(runtime.calls) == 1
    finally:
        await channel.close()
        await server.stop(grace=1)


async def test_dispatcher_runtime_retries_exec_on_503_and_reuses_idempotency_key(
    monkeypatch,
):
    """审查 M10：dispatcher 并发满（503 sandbox_capacity）时有限重试，复用同一幂等键。"""
    monkeypatch.setattr(runtime_mod, "_RETRY_BACKOFF_SEC", 0.0)
    runtime = DispatcherRuntime("127.0.0.1:9100")
    calls: list[tuple[str, dict]] = []
    responses = [
        (503, {"error_code": "sandbox_capacity", "error": "满"}),
        (200, {"status": "completed", "exit_code": 0, "stdout": "ok"}),
    ]

    async def fake_post(path, payload, timeout):
        calls.append((path, dict(payload)))
        return responses.pop(0)

    monkeypatch.setattr(runtime, "_post", fake_post)
    outcome = await runtime.run(
        ExecSpec(
            skill="demo",
            script="scripts/a.py",
            content="print(1)",
            request_id="idem-1",
        )
    )
    assert outcome.status == "completed"
    assert len(calls) == 2
    assert {payload["request_id"] for _path, payload in calls} == {"idem-1"}


async def test_dispatcher_runtime_gives_up_after_bounded_503_retries(monkeypatch):
    """503 持续存在时到上限就返回失败，不无限重试。"""
    monkeypatch.setattr(runtime_mod, "_RETRY_BACKOFF_SEC", 0.0)
    runtime = DispatcherRuntime("127.0.0.1:9100")
    calls = 0

    async def fake_post(path, payload, timeout):
        nonlocal calls
        calls += 1
        return 503, {"error_code": "sandbox_capacity", "error": "满"}

    monkeypatch.setattr(runtime, "_post", fake_post)
    outcome = await runtime.run(
        ExecSpec(skill="demo", script="scripts/a.py", content="x", request_id="r")
    )
    assert outcome.status == "failed"
    assert outcome.error_code == "sandbox_capacity"
    assert calls == runtime_mod._EXEC_ATTEMPTS  # noqa: SLF001


async def test_dispatcher_runtime_cancel_retries_transient_failures(monkeypatch):
    """审查 M10：取消路径有限重试；中途恢复即成功。"""
    monkeypatch.setattr(runtime_mod, "_RETRY_BACKOFF_SEC", 0.0)
    runtime = DispatcherRuntime("127.0.0.1:9100")
    attempts = 0

    async def fake_request(method, path, payload, timeout):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise OSError("connection reset")
        return 200, {"cancelled": True}

    monkeypatch.setattr(runtime, "_request", fake_request)
    assert await runtime.cancel("req-cancel") is True
    assert attempts == 3


async def test_dispatcher_runtime_cancel_gives_up_explicitly(monkeypatch, caplog):
    """持续失败时明确放弃（返回 False）并记日志，不假装取消成功。"""
    monkeypatch.setattr(runtime_mod, "_RETRY_BACKOFF_SEC", 0.0)
    runtime = DispatcherRuntime("127.0.0.1:9100")
    attempts = 0

    async def fake_request(method, path, payload, timeout):
        nonlocal attempts
        attempts += 1
        raise OSError("down")

    monkeypatch.setattr(runtime, "_request", fake_request)
    with caplog.at_level("ERROR", logger="services.studio.dispatcher_runtime"):
        assert await runtime.cancel("req-cancel") is False
    assert attempts == runtime_mod._CANCEL_ATTEMPTS  # noqa: SLF001
    assert "放弃" in caplog.text
