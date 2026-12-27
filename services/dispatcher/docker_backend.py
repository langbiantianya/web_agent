"""Docker 后端：每个请求起一个一次性容器（skill-service §2.4、§7、§9）。

**危险的东西只在这里**：dispatcher 持有 Docker socket，但从不执行 ``content``——
它只按固定模板 create / start / logs / remove。做决定的不是调用方：
镜像、网络、capabilities、资源上限全部来自服务端模板。

沙箱镜像的入口是 ``python -m services.sandbox.runner``；payload 由 dispatcher 写在
一个对 Docker daemon 可见的目录里，再以**只读 bind mount** 挂到
``/run/sandbox/payload.json``（容器 rootfs 是只读的，所以不能用 put_archive）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import shutil
import tempfile
import threading
import time
from pathlib import Path

from services.dispatcher.backend import SandboxError
from services.dispatcher.config import DispatcherConfig
from services.sandbox.protocol import (
    MAX_FRAME_BYTES,
    SandboxResult,
    SandboxSpec,
    build_payload,
    parse_frames,
)

logger = logging.getLogger(__name__)


def _secure_payload_permissions(exec_dir: Path, payload_path: Path) -> None:
    """收紧一次执行的 payload 目录/文件权限（I6）。

    ``mkdtemp`` 给的是 0700，但沙箱以固定 uid 1000 运行，必须让 uid 1000
    读得到：把目录和文件 chown 给它，再收到 0700 / 0600——同宿主的其他本地
    用户就再也读不到脚本正文。

    dispatcher 不是 root 时 chown 会失败（本地测试、rootless 环境）：这时只
    能退回原来的 0755 / 0644 并记 warning，否则沙箱读不到 payload、所有执行
    都会失败——可用性优先于权限收紧。

    Args:
        exec_dir: 本次执行的临时目录。
        payload_path: 目录里的 ``payload.json``。
    """
    if os.name == "nt":
        # Windows 没有 uid/gid 语义；保持原来的权限调用（只影响只读标志）。
        os.chmod(exec_dir, 0o755)
        os.chmod(payload_path, 0o644)
        return
    try:
        os.chown(exec_dir, _SANDBOX_UID, _SANDBOX_GID)
        os.chown(payload_path, _SANDBOX_UID, _SANDBOX_GID)
    except OSError as exc:
        logger.warning(
            "无法把 payload 归属到沙箱用户 %s（%s），退回 0755/0644",
            _SANDBOX_USER,
            exc,
        )
        os.chmod(exec_dir, 0o755)
        os.chmod(payload_path, 0o644)
        return
    os.chmod(exec_dir, 0o700)
    os.chmod(payload_path, 0o600)

# 容器内的 payload 路径（与 runner 的默认值一致）。
_PAYLOAD_DIR = "/run/sandbox"
_PAYLOAD_NAME = "payload.json"

# 沙箱容器的运行身份（固定模板的一部分，调用方不能改）。
_SANDBOX_USER = "1000:1000"
_SANDBOX_UID = 1000
_SANDBOX_GID = 1000

# 沙箱容器的归属标签——启动期按它回收上一次进程留下的容器（I6）。
_OWNER_LABEL = "studio.io/owner"
_OWNER_VALUE = "dispatcher"
# 残留 payload 目录的前缀（tempfile.mkdtemp(prefix="sbx-")）。
_STALE_PAYLOAD_PREFIX = "sbx-"

# 删除容器失败时的重试次数与间隔（I6）：Docker 偶尔会瞬时失败（容器正在
# 退出、daemon 正忙），失败一次就放弃会让容器一直留在 Docker 里。
_REMOVE_ATTEMPTS = 3
_REMOVE_RETRY_DELAY_SEC = 0.2

# 一次沙箱的固定资源上限（§13.1）。请求不能改这些值。
_MEMORY_LIMIT = "512m"
_CPU_LIMIT = 1_000_000_000  # nano_cpus = 1 CPU
_PIDS_LIMIT = 256
_TMPFS_SIZE = "64m"

# 容器环境变量白名单（§6.3）——不放任何调用方给的东西。
_ENV = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "HOME": "/tmp",
    "LANG": "C.UTF-8",
    "TZ": "UTC",
    "PYTHONUNBUFFERED": "1",
    "PYTHONDONTWRITEBYTECODE": "1",
}


class DockerBackend:
    """用 Docker 起一次性沙箱。"""

    def __init__(self, config: DispatcherConfig) -> None:
        """记住配置；Docker 客户端懒创建。

        Args:
            config: dispatcher 配置。
        """
        self.config = config
        self._client = None
        self._lock = threading.Lock()
        self._containers: dict[str, object] = {}
        self._cancelled: set[str] = set()
        self._seccomp_security_opt: str | None = None
        # 回收计数（I6）：dispatcher 没有 metrics 模块，计数通过 /health 暴露。
        self._cleanup_stats: dict[str, int] = {
            "containers_removed": 0,
            "containers_failed": 0,
            "payload_dirs_removed": 0,
            "payload_dirs_failed": 0,
            "remove_retries": 0,
        }

    def _bump(self, key: str, delta: int = 1) -> None:
        """给一个清理计数加值（线程安全）。

        Args:
            key: 计数字段名。
            delta: 增量。
        """
        with self._lock:
            self._cleanup_stats[key] = self._cleanup_stats.get(key, 0) + delta

    def stats(self) -> dict[str, int]:
        """返回资源回收计数（供 ``/health`` 暴露，I6）。"""
        with self._lock:
            return dict(self._cleanup_stats)

    def _docker(self):  # noqa: ANN202 - 返回 docker.DockerClient
        """懒创建 Docker 客户端。

        Raises:
            SandboxError: 没装 docker SDK，或连不上 Docker。
        """
        try:
            import docker
        except ImportError as exc:  # pragma: no cover - 镜像里一定装了
            raise SandboxError(
                "dispatcher 镜像里没有 docker SDK", code="sandbox_unavailable"
            ) from exc
        with self._lock:
            if self._client is None:
                try:
                    self._client = docker.DockerClient(
                        base_url=self.config.docker_socket, version="auto"
                    )
                except Exception as exc:  # noqa: BLE001
                    raise SandboxError(
                        f"连不上 Docker（{self.config.docker_socket}）：{exc}",
                        code="sandbox_unavailable",
                    ) from exc
            return self._client

    async def health(self) -> bool:
        """Docker 是否可达。"""
        try:
            return bool(await asyncio.to_thread(lambda: self._docker().ping()))
        except Exception:  # noqa: BLE001
            return False

    async def prepare(self) -> None:
        """启动期预热镜像并加载自定义 seccomp profile。

        Raises:
            SandboxError: profile 非法，或镜像无法在启动预算内准备好。
        """
        await asyncio.to_thread(self._prepare_sync)

    def _prepare_sync(self) -> None:
        """同步准备动作，供启动期和首个请求兜底使用。"""
        self._seccomp_security_opt_sync()
        # 回收上一次 dispatcher 进程留下的容器与 payload 目录（I6）：被
        # SIGKILL / 重启时 run() 的 finally 没机会跑，它们会一直占磁盘。
        self._cleanup_stale_containers_sync()
        self._cleanup_stale_payloads_sync()
        if not self.config.prewarm_images:
            return
        client = self._docker()
        for name, ref in self.config.images:
            try:
                client.images.get(ref)
            except Exception:  # noqa: BLE001 - 各 SDK/引擎异常类型不统一
                try:
                    logger.info("预热镜像：%s", ref)
                    client.images.pull(ref)
                except Exception as exc:  # noqa: BLE001
                    raise SandboxError(
                        f"镜像「{name}」预热失败：{exc}",
                        code="sandbox_unavailable",
                    ) from exc

    def _cleanup_stale_containers_sync(self) -> None:
        """删掉上一次 dispatcher 进程留下的沙箱容器（按 owner 标签）。"""
        try:
            client = self._docker()
        except SandboxError as exc:
            logger.warning("跳过启动期残留容器清理：%s", exc)
            return
        try:
            stale = client.containers.list(
                all=True, filters={"label": f"{_OWNER_LABEL}={_OWNER_VALUE}"}
            )
        except Exception as exc:  # noqa: BLE001 - 各 SDK 异常类型不统一
            logger.warning("查询残留沙箱容器失败：%s", exc)
            return
        removed = 0
        for container in stale or []:
            if self._remove_container_sync(container, reason="stale"):
                removed += 1
        if removed:
            logger.info("启动期清理了 %s 个残留沙箱容器", removed)

    def _cleanup_stale_payloads_sync(self) -> None:
        """删掉 payload 目录里上一次执行遗留的 ``sbx-*`` 目录。"""
        payload_dir = Path(self.config.payload_dir)
        try:
            entries = list(payload_dir.glob(f"{_STALE_PAYLOAD_PREFIX}*"))
        except OSError as exc:
            logger.warning("遍历 payload 目录失败：%s（%s）", payload_dir, exc)
            return
        for entry in entries:
            if entry.is_symlink() or not entry.is_dir():
                continue
            try:
                shutil.rmtree(entry)
                self._bump("payload_dirs_removed")
            except OSError as exc:
                self._bump("payload_dirs_failed")
                logger.warning("删除残留 payload 目录失败：%s（%s）", entry, exc)

    def _remove_container_sync(self, container, *, reason: str = "") -> bool:
        """强制删除一个沙箱容器；失败会重试并计数（I6）。

        收尾路径上不能抛异常——删不掉就留给下次启动期清理再试。

        Args:
            container: Docker 容器对象。
            reason: 日志里标明是谁在删（``stale`` / ``run`` / ``cancel``）。

        Returns:
            删掉了返回 ``True``；重试用完仍失败返回 ``False``。
        """
        last_exc: Exception | None = None
        for attempt in range(1, _REMOVE_ATTEMPTS + 1):
            try:
                container.remove(force=True)
                self._bump("containers_removed")
                return True
            except Exception as exc:  # noqa: BLE001 - 各 SDK 异常类型不统一
                last_exc = exc
                if attempt < _REMOVE_ATTEMPTS:
                    self._bump("remove_retries")
                    time.sleep(_REMOVE_RETRY_DELAY_SEC)
        self._bump("containers_failed")
        logger.warning(
            "删除沙箱容器失败（%s，已重试 %s 次）：%s",
            reason,
            _REMOVE_ATTEMPTS,
            last_exc,
        )
        return False

    def _seccomp_security_opt_sync(self) -> str | None:
        """读取并编码 Docker API 接受的 seccomp 安全选项。

        Docker SDK 的 ``security_opt`` 透传到 daemon。自定义策略必须以压缩 JSON
        内联在 ``seccomp=`` 后；传 dispatcher 容器内路径时，daemon 会把它当作
        JSON 解析并拒绝。

        Returns:
            ``seccomp=<json>``；关闭自定义 profile 时返回 ``None``。
        """
        if self._seccomp_security_opt is not None:
            return self._seccomp_security_opt
        if not self.config.require_custom_seccomp:
            return None
        source = Path(self.config.seccomp_profile)
        try:
            raw = source.read_bytes()
            data = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SandboxError(
                f"读取 seccomp profile 失败：{source}（{exc}）",
                code="sandbox_unavailable",
            ) from exc
        if not isinstance(data, dict) or not data.get("defaultAction"):
            raise SandboxError(
                f"seccomp profile 形状非法：{source}",
                code="sandbox_unavailable",
            )
        encoded = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
        self._seccomp_security_opt = f"seccomp={encoded}"
        return self._seccomp_security_opt

    async def close(self) -> None:
        """关掉客户端。"""
        client = self._client
        self._client = None
        if client is not None:
            try:
                await asyncio.to_thread(client.close)
            except Exception:  # noqa: BLE001
                pass

    async def run(self, spec: SandboxSpec) -> SandboxResult:
        """在一次性容器里跑一次。

        Args:
            spec: 执行输入。

        Returns:
            :class:`~services.sandbox.protocol.SandboxResult`。

        Raises:
            SandboxError: 镜像不在目录里 / Docker 不可用 / 起不来。
        """
        execution_id = self._execution_id(spec)
        try:
            return await asyncio.to_thread(
                self._run_sync, spec, execution_id
            )
        except asyncio.CancelledError:
            await self.cancel(execution_id)
            raise

    async def cancel(self, execution_id: str) -> bool:
        """立即强制删除对应的一次性容器。"""
        if not execution_id:
            return False
        with self._lock:
            container = self._containers.get(execution_id)
            self._cancelled.add(execution_id)
        if container is None:
            return False
        try:
            return await asyncio.to_thread(
                self._remove_container_sync, container, reason="cancel"
            )
        except Exception:  # noqa: BLE001 - _remove_container_sync 已吞异常
            logger.debug("强制删除沙箱 %s 失败", execution_id, exc_info=True)
            return False

    @staticmethod
    def _execution_id(spec: SandboxSpec) -> str:
        """优先用调用方 request_id 作为容器索引。"""
        return (spec.request_id or f"anon-{secrets.token_hex(8)}")[:128]

    def _run_sync(
        self, spec: SandboxSpec, execution_id: str = ""
    ) -> SandboxResult:
        """同步实现（在线程里跑，避免堵事件循环）。"""
        execution_id = execution_id or self._execution_id(spec)
        image_name = (spec.image or "default").strip()
        image_ref = self.config.image_ref(image_name)
        if image_ref is None:
            raise SandboxError(
                f"镜像目录里没有「{image_name}」", code="image_unknown"
            )
        timeout_ms = min(
            int(spec.timeout_ms or self.config.max_timeout_ms),
            self.config.max_timeout_ms,
        )
        timeout_sec = max(1.0, timeout_ms / 1000.0)
        nonce = secrets.token_hex(16)
        payload = build_payload(spec, nonce)
        client = self._docker()
        container = None
        exec_dir: Path | None = None
        started_at = time.monotonic()
        startup_ms = 0
        image_startup_ms = 0
        timed_out = False
        try:
            seccomp_security_opt = self._seccomp_security_opt_sync()
            security_opt = ["no-new-privileges"]
            if seccomp_security_opt:
                security_opt.append(seccomp_security_opt)
            # payload 写在 dispatcher 的目录里，再以**只读 bind mount** 挂进沙箱。
            # 这个目录必须对 Docker daemon 可见（lab 里从宿主机 bind mount 进来）；
            # 为什么不用 put_archive：read-only rootfs 下写容器文件系统会被 Docker 拒。
            payload_dir = Path(self.config.payload_dir)
            payload_dir.mkdir(parents=True, exist_ok=True)
            exec_dir = Path(tempfile.mkdtemp(prefix=_STALE_PAYLOAD_PREFIX, dir=payload_dir))
            payload_path = exec_dir / _PAYLOAD_NAME
            payload_path.write_bytes(payload)
            # 目录 0700、文件 0600 并且归属沙箱 uid（I6）：payload 里有脚本
            # 正文 + stdin + argv，放在宿主 bind mount 上不能再让同宿主其他
            # 本地用户读到；沙箱以 uid 1000 运行，靠 chown 才穿得过去。
            _secure_payload_permissions(exec_dir, payload_path)

            try:
                container = client.containers.create(
                    image_ref,
                    command=["python", "-m", "services.sandbox.runner"],
                    network_disabled=True,
                    read_only=True,
                    user=_SANDBOX_USER,
                    # runner 用 ``python -m services.sandbox.runner`` 启动，必须
                    # 从镜像里装了包的 /app 解析模块；脚本进程自己的工作目录仍由
                    # runner 在 /tmp 下另建，不会把用户文件写进只读 rootfs。
                    working_dir="/app",
                    cap_drop=["ALL"],
                    security_opt=security_opt,
                    pids_limit=_PIDS_LIMIT,
                    mem_limit=_MEMORY_LIMIT,
                    nano_cpus=_CPU_LIMIT,
                    tmpfs={"/tmp": f"rw,size={_TMPFS_SIZE}"},
                    volumes={
                        str(exec_dir): {"bind": _PAYLOAD_DIR, "mode": "ro"}
                    },
                    environment=dict(_ENV),
                    labels={
                        "studio.io/owner": "dispatcher",
                        "studio.io/request_id": (spec.request_id or "")[:64],
                        "studio.io/traceparent": (spec.traceparent or "")[:96],
                    },
                )
            except Exception as exc:  # noqa: BLE001
                raise SandboxError(
                    f"创建沙箱失败：{exc}", code="sandbox_start_failed"
                ) from exc
            with self._lock:
                self._containers[execution_id] = container

            image_started_at = time.monotonic()
            try:
                container.start()
            except Exception as exc:  # noqa: BLE001
                raise SandboxError(
                    f"启动沙箱失败：{exc}", code="sandbox_start_failed"
                ) from exc
            image_startup_ms = int(
                (time.monotonic() - image_started_at) * 1000
            )
            startup_ms = int((time.monotonic() - started_at) * 1000)

            # 启动时间也算在调用方的时限里（§8.1「从发出算起」）。
            remaining = max(1.0, timeout_sec - startup_ms / 1000.0)
            try:
                container.wait(timeout=remaining)
            except Exception as exc:  # noqa: BLE001 - 可能是超时，也可能是 API 错误
                if execution_id in self._cancelled:
                    return SandboxResult(
                        status="cancelled",
                        exit_code=-1,
                        error="沙箱执行已取消",
                        error_code="cancelled",
                        duration_ms=int(
                            (time.monotonic() - started_at) * 1000
                        ),
                        startup_ms=startup_ms,
                        image_startup_ms=image_startup_ms,
                        sandbox_id=(container.id or "")[:12],
                    )
                elapsed = time.monotonic() - started_at
                if elapsed >= timeout_sec - 0.5:
                    timed_out = True
                else:
                    raise SandboxError(
                        f"等待沙箱失败：{exc}", code="sandbox_wait_failed"
                    ) from exc

            state = (container.attrs or {}).get("State", {}) or {}
            logs = b""
            try:
                logs = container.logs(stdout=True, stderr=False)
            except Exception:  # noqa: BLE001
                logs = b""
            if len(logs) > MAX_FRAME_BYTES:
                raise SandboxError(
                    "沙箱控制帧超过上限", code="sandbox_result_lost"
                )

            exit_code = int(state.get("ExitCode", -1))
            oom = bool(state.get("OOMKilled", False))
            elapsed_ms = int((time.monotonic() - started_at) * 1000)

            if timed_out:
                return SandboxResult(
                    status="timeout",
                    exit_code=-1,
                    error=f"沙箱执行超时（{timeout_ms} 毫秒），已删除容器",
                    error_code="sandbox_timeout",
                    duration_ms=elapsed_ms,
                    startup_ms=startup_ms,
                    image_startup_ms=image_startup_ms,
                    sandbox_id=(container.id or "")[:12],
                )
            if execution_id in self._cancelled:
                return SandboxResult(
                    status="cancelled",
                    exit_code=-1,
                    error="沙箱执行已取消",
                    error_code="cancelled",
                    duration_ms=elapsed_ms,
                    startup_ms=startup_ms,
                    image_startup_ms=image_startup_ms,
                    sandbox_id=(container.id or "")[:12],
                )
            if oom:
                return SandboxResult(
                    status="limited",
                    exit_code=-1,
                    error="沙箱内存超出限额（OOMKilled）",
                    error_code="sandbox_oom",
                    duration_ms=elapsed_ms,
                    startup_ms=startup_ms,
                    image_startup_ms=image_startup_ms,
                    sandbox_id=(container.id or "")[:12],
                )
            try:
                parsed = parse_frames(logs.decode("utf-8", errors="replace"))
            except Exception as exc:  # noqa: BLE001
                try:
                    stderr_logs = container.logs(stdout=False, stderr=True)
                except Exception:  # noqa: BLE001
                    stderr_logs = b""
                return SandboxResult(
                    status="failed",
                    exit_code=exit_code,
                    stdout="",
                    stderr=(stderr_logs or logs)[:2000].decode(
                        "utf-8", errors="replace"
                    ),
                    error=f"沙箱没有返回可解析的结果：{exc}",
                    error_code="sandbox_result_lost",
                    duration_ms=elapsed_ms,
                    startup_ms=startup_ms,
                    image_startup_ms=image_startup_ms,
                    sandbox_id=(container.id or "")[:12],
                )

            status = str(parsed.get("status") or "completed")
            error_code = str(parsed.get("error_code") or "")
            exit_code = int(parsed.get("exit_code", exit_code))
            if status == "completed" and exit_code in (-9, 137):
                status = "limited"
                error_code = error_code or "sandbox_signal"
            return SandboxResult(
                status=status,
                exit_code=exit_code,
                stdout=parsed["stdout"].decode("utf-8", errors="replace"),
                stderr=parsed["stderr"].decode("utf-8", errors="replace"),
                truncated=bool(parsed.get("truncated")),
                duration_ms=int(parsed.get("duration_ms") or elapsed_ms),
                error=(
                    "沙箱执行超时"
                    if status == "timeout"
                    else "沙箱输出超过上限"
                    if status == "limited" and error_code == "output_limit"
                    else "沙箱内存超出限额（OOMKilled）"
                    if status == "limited" and error_code == "sandbox_oom"
                    else "沙箱被信号杀掉"
                    if status == "limited" and error_code == "sandbox_signal"
                    else ""
                ),
                error_code=error_code,
                startup_ms=startup_ms,
                image_startup_ms=image_startup_ms,
                sandbox_id=(container.id or "")[:12],
                cpu_seconds=float(parsed.get("cpu_seconds") or 0),
                peak_memory_bytes=int(parsed.get("peak_memory_bytes") or 0),
            )
        finally:
            with self._lock:
                self._containers.pop(execution_id, None)
                self._cancelled.discard(execution_id)
            if container is not None:
                self._remove_container_sync(container, reason="run")
            if exec_dir is not None:
                try:
                    shutil.rmtree(exec_dir)
                except OSError as exc:
                    self._bump("payload_dirs_failed")
                    logger.warning("删除 payload 目录失败：%s（%s）", exec_dir, exc)
                else:
                    self._bump("payload_dirs_removed")
