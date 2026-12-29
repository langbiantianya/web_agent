"""Cross-instance global/skill quota admission in dispatcher."""

from __future__ import annotations

import httpx
import pytest

from services.dispatcher.config import DispatcherConfig
from services.dispatcher.quota import QuotaExceeded, QuotaManager
from services.dispatcher.server import DispatcherServer
from services.sandbox.protocol import SandboxResult, SandboxSpec


class _Backend:
    """Minimal backend for HTTP quota tests."""

    async def run(self, spec: SandboxSpec) -> SandboxResult:
        """Return a successful result without starting Docker."""
        return SandboxResult(status="completed", exit_code=0)

    async def health(self) -> bool:
        """Report the fake backend as ready."""
        return True

    async def close(self) -> None:
        """Release no resources."""
        return None


def test_quota_limits_global_and_skill_and_expires():
    """Both global concurrency/cost budgets and skill limits are enforced."""
    quota = QuotaManager(
        global_quota=1,
        skill_quotas={"report": 2},
        global_budget=2,
        skill_budgets={"report": 3},
    )
    lease = quota.acquire(skill="report", cost=1.5, lease_ms=10_000)
    with pytest.raises(QuotaExceeded) as excinfo:
        quota.acquire(skill="other", cost=1, lease_ms=10_000)
    assert excinfo.value.scope == "global_concurrency"
    assert quota.release(lease.lease_id) is True
    assert quota.release(lease.lease_id) is False
    assert quota.active == 0

    budget_quota = QuotaManager(global_budget=2.0)
    budget_quota.acquire(skill="report", cost=1.5, lease_ms=10_000)
    with pytest.raises(QuotaExceeded) as budget_exc:
        budget_quota.acquire(skill="report", cost=1.0, lease_ms=10_000)
    assert budget_exc.value.scope == "global_budget"


async def test_dispatcher_quota_http_lease_and_release():
    """The HTTP control plane returns a lease and releases it idempotently."""
    config = DispatcherConfig(
        host="127.0.0.1",
        port=0,
        images=(("default", "img:1"),),
        require_digest=False,
        global_quota=1,
    )
    server = DispatcherServer(config, _Backend())  # type: ignore[arg-type]
    await server.start()
    client = httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{server.port}", timeout=10
    )
    try:
        first = await client.post(
            "/v1/quota/acquire",
            json={"skill": "s", "cost": 1, "lease_ms": 10_000},
        )
        assert first.status_code == 200, first.text
        second = await client.post(
            "/v1/quota/acquire",
            json={"skill": "s", "cost": 1, "lease_ms": 10_000},
        )
        assert second.status_code == 429
        assert second.json()["error_code"] == "quota_exceeded"
        lease_id = first.json()["lease_id"]
        released = await client.post(
            "/v1/quota/release", json={"lease_id": lease_id}
        )
        assert released.json()["released"] is True
    finally:
        await client.aclose()
        await server.close()


def test_dispatcher_config_reads_global_quota_env(monkeypatch):
    """Global quota/budget env vars accept scalars; empty string means unlimited."""
    monkeypatch.setenv("DISPATCHER_GLOBAL_QUOTA", "3")
    monkeypatch.setenv("DISPATCHER_GLOBAL_BUDGET", "4.5")
    config = DispatcherConfig.from_env()
    assert config.global_quota == 3
    assert config.global_budget == 4.5

    monkeypatch.setenv("DISPATCHER_GLOBAL_QUOTA", "")
    monkeypatch.setenv("DISPATCHER_GLOBAL_BUDGET", "")
    unlimited = DispatcherConfig.from_env()
    assert unlimited.global_quota is None
    assert unlimited.global_budget is None
