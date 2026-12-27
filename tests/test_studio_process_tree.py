"""I5：超时必须杀掉**整棵进程树**，不能只杀父进程。

设计审查报告 I5 指出 Windows 上三条路径都杀不到孙进程：父进程已退出时提前
``return``、只 ``proc.terminate()``、父进程在宽限期内退出就跳过 ``taskkill``。
这里用真实子进程复现两类场景：

1. 父进程还活着（``time.sleep``），孙进程活着——超时要两个都杀掉；
2. 父进程把孙进程 spawn 出来后**立刻退出**——孙进程继承着管道，``_collect``
   照样判成超时，而父进程的 ``returncode`` 已经非 ``None``（旧实现会在这里
   提前 ``return``，孙进程存活）。

断言：``outcome.status == "timeout"`` 且孙进程在有限时间内消失。
"""

from __future__ import annotations

import asyncio
import ctypes
import os
import sys
import time
from pathlib import Path

import pytest

from services.studio.config import StudioConfig
from services.studio.executor import STATUS_TIMEOUT, ScriptRunner

# 父进程脚本：起一个睡 60 秒的孙进程，把孙进程 pid 写进文件，然后
# ``tail`` 决定父进程自己是活着（sleep）还是立刻退出。
_SCRIPT = """
import subprocess
import sys
import time

child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"]
)
with open({pidfile!r}, "w", encoding="utf-8") as fh:
    fh.write(str(child.pid))
{tail}
"""


def _pid_alive(pid: int) -> bool:
    """进程是否还活着（Windows 走查询接口，POSIX 走信号 0）。

    Args:
        pid: 进程号。

    Returns:
        还活着返回 ``True``。
    """
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_ulong,
        ]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_ulong),
        ]
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        # PROCESS_QUERY_LIMITED_INFORMATION
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            # STILL_ACTIVE
            return code.value == 259
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # 僵尸进程对 kill(pid, 0) 仍然成功，但已经不算活着。
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
            if fields and fields[0] == "Z":
                return False
        except OSError:
            pass
    return True


async def _wait_dead(pid: int, timeout: float = 5.0) -> bool:
    """等进程消失。

    Args:
        pid: 进程号。
        timeout: 最多等几秒。

    Returns:
        消失了返回 ``True``；到点还活着返回 ``False``。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        await asyncio.sleep(0.05)
    return not _pid_alive(pid)


@pytest.mark.parametrize(
    ("tail", "label"),
    [
        ("time.sleep(60)", "parent_alive"),
        ("", "parent_exited"),
    ],
)
def test_timeout_kills_grandchild_process(tmp_path: Path, tail: str, label: str):
    """超时/收尾时孙进程必须一并被杀掉（父进程死活都一样）。"""

    async def _run() -> None:
        pidfile = tmp_path / f"{label}.pid"
        script = _SCRIPT.format(pidfile=str(pidfile), tail=tail)
        runner = ScriptRunner(StudioConfig(languages=("python",)))
        started = time.monotonic()
        outcome = await runner.run(
            language="python",
            content=script,
            timeout_ms=1500,
        )
        elapsed = time.monotonic() - started
        assert outcome.status == STATUS_TIMEOUT
        # 超时后不该再拖着等很久。
        assert elapsed < 10

        # 孙进程 pid 必须已经写出来了——否则这个测试没有测到真正的东西。
        assert pidfile.exists(), "父进程没来得及写出孙进程 pid"
        grandchild = int(pidfile.read_text(encoding="utf-8").strip())
        assert grandchild != os.getpid()
        # 超时之后孙进程必须在有限时间内死掉。
        assert await _wait_dead(grandchild), (
            f"孙进程 {grandchild} 在 {label} 场景下仍然存活"
        )

    asyncio.run(_run())
