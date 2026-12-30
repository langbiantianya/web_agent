"""studio → dispatcher 的客户端（skill-service §2.4）。

为什么不用 httpx：studio 镜像**只装 grpcio + protobuf**（§12.1 的原则）。为了一个
内部 POST 引入一个 HTTP 客户端不划算，所以这里用标准库的 ``asyncio.open_connection``
手写一个很小的 HTTP/1.1 客户端——请求只有一种形状，响应也只有 JSON。

dispatcher 不可达时返回 ``status=failed`` 的结果（而不是抛 gRPC 错误）：这次执行
已经被接受了，模型应该看到「强隔离暂不可用」，而不是整个工具调用变成服务故障。
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any
from urllib.parse import quote

from services.studio.executor import (
    STATUS_FAILED,
    ExecOutcome,
)
from services.sandbox.protocol import BundleError, encode_bundle_files
from services.studio.launcher import ExecSpec

logger = logging.getLogger(__name__)

# 连 dispatcher 的建连超时（秒）。
_CONNECT_TIMEOUT = 5.0

# 响应头最多多少行。
_MAX_HEADERS = 64

# 执行请求在 dispatcher 503（并发满）时的有限重试（审查 M10）。同一次逻辑
# 执行复用同一个 request_id，幂等键保证重试不会起第二个沙箱。
_EXEC_ATTEMPTS = 3

# 取消路径的有限重试（审查 M10）：3 次 × 1.5s + 退避，总时长落在调用方 5s
# 取消等待预算内；全部失败时明确放弃并返回 False。
_CANCEL_ATTEMPTS = 3
_CANCEL_TIMEOUT_SEC = 1.5
_RETRY_BACKOFF_SEC = 0.2


class QuotaAdmissionError(RuntimeError):
    """共享配额准入失败。

    ``code`` 区分两种失败：``quota_exceeded``（配额确实超限，请求应被拒绝）
    与 ``quota_unavailable``（准入组件不可达/协议异常，调用方应降级而不是
    谎报超限）。
    """

    def __init__(self, code: str, detail: str) -> None:
        """Record the machine-readable code and human-readable detail."""
        self.code = code or "quota_unavailable"
        self.detail = detail
        super().__init__(f"{self.code}: {detail}")


class DispatcherRuntime:
    """把一次执行 POST 给 dispatcher。"""

    def __init__(self, addr: str) -> None:
        """记住地址。

        Args:
            addr: ``host:port``，如 ``studio-dispatcher:9100``。
        """
        self.addr = (addr or "").strip()
        host, _, port = self.addr.rpartition(":")
        self.host = host
        try:
            self.port = int(port)
        except ValueError:
            self.port = 0

    async def run(self, spec: ExecSpec) -> ExecOutcome:
        """在一次性沙箱里跑一次。

        Args:
            spec: 执行输入。

        Returns:
            :class:`~services.studio.executor.ExecOutcome`。
        """
        if not self.host or not self.port:
            return _failed(
                f"沙箱调度器地址不合法：{self.addr!r}",
                "sandbox_unavailable",
            )
        try:
            bundle = encode_bundle_files(spec.files)
        except BundleError as exc:
            return _failed(f"技能 CLI 附加文件不合法：{exc}", "invalid_bundle")
        payload = {
            "skill": spec.skill,
            "script": spec.script,
            "language": spec.language,
            "content": spec.content,
            "files": bundle,
            "argv": list(spec.argv),
            "stdin": spec.stdin,
            "timeout_ms": spec.timeout_ms,
            "image": spec.image,
            "request_id": spec.request_id,
            "traceparent": spec.traceparent,
        }
        timeout = max(5.0, (spec.timeout_ms or 60_000) / 1000.0 + 30.0)
        for attempt in range(1, _EXEC_ATTEMPTS + 1):
            try:
                status, data = await self._post("/v1/exec", payload, timeout)
            except (OSError, asyncio.TimeoutError) as exc:
                logger.warning("连不上沙箱调度器（%s）：%s", self.addr, exc)
                return _failed(
                    f"连不上沙箱调度器（{self.addr}）：{exc}",
                    "sandbox_unavailable",
                )
            except Exception as exc:  # noqa: BLE001 - 协议坏了也要回灌，不炸节点
                logger.warning("沙箱调度器响应异常（%s）：%s", self.addr, exc)
                return _failed(f"沙箱调度器响应异常：{exc}", "sandbox_protocol")

            if status != 200:
                error_code = str(data.get("error_code") or "sandbox_error")
                # dispatcher 并发满返回 503 sandbox_capacity：有限退避重试。
                # 重试复用同一个 request_id，幂等键保证不会起第二个沙箱。
                if (
                    status == 503
                    and error_code == "sandbox_capacity"
                    and attempt < _EXEC_ATTEMPTS
                ):
                    logger.info(
                        "沙箱调度器繁忙，退避后重试（%s/%s）：%s",
                        attempt,
                        _EXEC_ATTEMPTS,
                        spec.request_id,
                    )
                    await asyncio.sleep(_RETRY_BACKOFF_SEC * attempt)
                    continue
                return _failed(
                    str(data.get("error") or f"dispatcher 返回 {status}"),
                    error_code,
                )
            return _to_outcome(data)
        # 循环内每条路径都会 return/continue，这里只是类型收口。
        return _failed("沙箱调度器重试已耗尽", "sandbox_capacity")

    async def close(self) -> None:
        """没有持久连接要关。"""
        return None

    async def cancel(self, request_id: str) -> bool:
        """通知 dispatcher 立即强删对应容器（审查 M10：有限重试）。

        最多 ``_CANCEL_ATTEMPTS`` 次、每次 1.5s 超时并带短退避；任一次返回
        HTTP 200 即按 ``cancelled`` 字段定论。全部尝试失败后**明确放弃**并
        返回 False——调用方据此知道容器可能仍在运行，不会把网络抖动误当成
        「已取消」。
        """
        if not request_id:
            return False
        path = f"/v1/exec/{quote(request_id, safe='')}/cancel"
        for attempt in range(1, _CANCEL_ATTEMPTS + 1):
            try:
                status, data = await self._request(
                    "POST", path, {}, _CANCEL_TIMEOUT_SEC
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 网络/协议异常都可重试
                logger.warning(
                    "取消沙箱请求失败（第 %s/%s 次）：%s（%s）",
                    attempt,
                    _CANCEL_ATTEMPTS,
                    request_id,
                    exc,
                )
            else:
                if status == 200:
                    return bool(data.get("cancelled"))
                logger.warning(
                    "取消沙箱返回非 200（第 %s/%s 次）：%s status=%s",
                    attempt,
                    _CANCEL_ATTEMPTS,
                    request_id,
                    status,
                )
            if attempt < _CANCEL_ATTEMPTS:
                await asyncio.sleep(_RETRY_BACKOFF_SEC * attempt)
        logger.error(
            "取消沙箱已放弃：%s（%s 次尝试均失败，容器可能仍在运行）",
            request_id,
            _CANCEL_ATTEMPTS,
        )
        return False

    async def acquire_quota(
        self,
        *,
        skill: str,
        cost: float,
        lease_ms: int,
    ) -> str:
        """向共享 dispatcher 申请跨实例租约。

        Returns:
            ``lease_id``；调用方必须在执行结束后 release。

        Raises:
            QuotaAdmissionError: dispatcher 拒绝（``quota_exceeded``）或不可达/
                协议异常（``quota_unavailable`` / ``quota_protocol``）。
        """
        try:
            status, data = await self._post(
                "/v1/quota/acquire",
                {
                    "skill": skill or "unknown",
                    "cost": max(0.001, float(cost)),
                    "lease_ms": max(1000, int(lease_ms)),
                },
                timeout=5.0,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 网络/协议异常统一归为不可用
            raise QuotaAdmissionError(
                "quota_unavailable", f"dispatcher 不可达（{self.addr}）：{exc}"
            ) from exc
        if status != 200:
            code = str(data.get("error_code") or "quota_unavailable")
            detail = str(data.get("error") or f"dispatcher 返回 {status}")
            raise QuotaAdmissionError(code, detail)
        lease_id = str(data.get("lease_id") or "")
        if not lease_id:
            raise QuotaAdmissionError(
                "quota_protocol", "dispatcher 没有返回 lease_id"
            )
        return lease_id

    async def release_quota(self, lease_id: str) -> bool:
        """释放共享租约。"""
        if not lease_id:
            return False
        try:
            status, data = await self._post(
                "/v1/quota/release", {"lease_id": lease_id}, timeout=5.0
            )
        except Exception:
            logger.warning("释放 dispatcher 配额失败：%s", lease_id, exc_info=True)
            return False
        return status == 200 and bool(data.get("released"))

    async def health(self, timeout: float = 2.0) -> bool:
        """dispatcher 是否就绪（启动期用）。

        Args:
            timeout: 超时（秒）。

        Returns:
            ``GET /health`` 返回 ready=True 时为 True；连不上/解析失败为 False。
        """
        try:
            status, data = await self._request("GET", "/health", None, timeout)
        except Exception:  # noqa: BLE001 - 探活失败就是不可用
            return False
        return status == 200 and bool(data.get("ready"))

    async def _post(
        self, path: str, payload: dict[str, Any], timeout: float
    ) -> tuple[int, dict[str, Any]]:
        """发一个 POST，返回 ``(状态码, JSON)``。"""
        return await self._request("POST", path, payload, timeout)

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None, timeout: float
    ) -> tuple[int, dict[str, Any]]:
        """发一个 HTTP 请求，返回 ``(状态码, JSON)``。"""
        body = (
            b""
            if payload is None
            else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        )
        headers = bytearray()
        headers.extend(f"{method} {path} HTTP/1.1\r\n".encode("latin-1"))
        headers.extend(f"Host: {self.addr}\r\n".encode("latin-1"))
        if payload is not None:
            headers.extend(
                b"Content-Type: application/json; charset=utf-8\r\n"
            )
        headers.extend(f"Content-Length: {len(body)}\r\n".encode("latin-1"))
        if isinstance(payload, dict) and payload.get("traceparent"):
            headers.extend(
                f"traceparent: {payload['traceparent']}\r\n".encode("latin-1")
            )
        headers.extend(b"Connection: close\r\n\r\n")
        request = bytes(headers) + body

        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port), timeout=_CONNECT_TIMEOUT
        )
        try:
            writer.write(request)
            await writer.drain()

            status_line = await asyncio.wait_for(reader.readline(), timeout=timeout)
            if not status_line:
                raise ValueError("dispatcher 没有返回状态行")
            parts = status_line.decode("latin-1").strip().split(" ", 2)
            status = int(parts[1])

            headers: dict[str, str] = {}
            for _ in range(_MAX_HEADERS):
                line = await asyncio.wait_for(reader.readline(), timeout=timeout)
                if line in (b"\r\n", b"\n", b""):
                    break
                name, sep, value = line.decode("latin-1").partition(":")
                if sep:
                    headers[name.strip().lower()] = value.strip()
            length = int(headers.get("content-length", "0") or 0)
            raw = await asyncio.wait_for(reader.readexactly(length), timeout=timeout) if length else b""
            data = json.loads(raw.decode("utf-8")) if raw else {}
            if not isinstance(data, dict):
                raise ValueError("dispatcher 的响应不是 JSON 对象")
            return status, data
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass


def _failed(message: str, code: str) -> ExecOutcome:
    """造一个「没跑成」的结果。"""
    return ExecOutcome(
        status=STATUS_FAILED,
        exit_code=-1,
        stdout="",
        stderr="",
        truncated=False,
        duration_ms=0,
        error=message,
        stdout_digest="",
        error_code=code,
    )


def _to_outcome(data: dict[str, Any]) -> ExecOutcome:
    """dispatcher 的 JSON → ``ExecOutcome``。"""
    status = str(data.get("status") or "failed")
    if status not in ("completed", "failed", "timeout", "limited", "cancelled"):
        status = "failed"
    return ExecOutcome(
        status=status,
        exit_code=int(data.get("exit_code", -1)),
        stdout=str(data.get("stdout") or ""),
        stderr=str(data.get("stderr") or ""),
        truncated=bool(data.get("truncated", False)),
        duration_ms=int(data.get("duration_ms", 0)),
        error=str(data.get("error") or ""),
        stdout_digest=str(data.get("stdout_digest") or ""),
        startup_ms=int(data.get("startup_ms", 0)),
        image_startup_ms=int(data.get("image_startup_ms", 0)),
        cpu_seconds=float(data.get("cpu_seconds") or 0),
        peak_memory_bytes=int(data.get("peak_memory_bytes") or 0),
        error_code=str(data.get("error_code") or ""),
    )
