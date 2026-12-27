"""Windows Job Object：把一次执行的进程树绑成一个可一次杀掉的对象（I5）。

## 为什么需要

脚本自己会 spawn 子进程（``start /B``、``subprocess.Popen``），超时的时候
``proc.terminate()`` / ``proc.kill()`` 只打得到**直接子进程**，孙进程继续跑、
继续占内存、继续持有句柄。POSIX 有进程组（``start_new_session`` + ``killpg``）
能一次全杀；Windows 的 ``CREATE_NEW_PROCESS_GROUP`` 只影响控制台信号，
``taskkill /F /T`` 又必须顺着**还活着的父进程**找子进程——父进程先退出就再也
找不到那些被重新挂走的孙进程。

Job Object 是内核对象，把进程及其全部后代绑在一起：

- ``TerminateJobObject`` 杀掉 job 里所有仍在的进程（父进程死活都无所谓）；
- ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` 在句柄关闭时一并收尾（studio 自己
  退出 / 进程被回收时，残留脚本不会变成孤儿）。

## 边界

- 非 Windows 平台上 :func:`create_job` 恒返回 ``None``，调用方走进程组那条路；
- 建不起来（被限制、权限不足）时同样返回 ``None``——调用方退回
  ``taskkill /F /T``，不因为拿不到 job 就让超时清理失效；
- **绑定时**进程已经起来了，理论上存在「子进程在绑定之前就 spawn 了孙进程」
  的窗口。Python 解释器启动本身要几十毫秒，这个窗口在实践中可以忽略；真漏了
  的话还有 ``taskkill /F /T`` 兜底。
"""

from __future__ import annotations

import ctypes
import logging
import os

logger = logging.getLogger(__name__)

#: ``JOBOBJECT_EXTENDED_LIMIT_INFORMATION`` 的信息类编号。
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9

#: 句柄关闭时把 job 里还活着的进程一起杀掉。
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000

#: ``OpenProcess`` 的访问权限：分配/设置配额（绑 job 要）与终止。
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001


class WindowsJob:
    """绑定整棵进程树的 Windows Job Object。"""

    def __init__(self) -> None:
        """建一个 job 并开启「关闭即杀」。

        Raises:
            OSError: 系统调用失败（调用方应退回 taskkill）。
        """
        kernel32 = _kernel32()
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW 失败")
        info = _ExtendedLimitInformation()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            handle,
            _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            error = ctypes.get_last_error()
            kernel32.CloseHandle(handle)
            raise OSError(error, "SetInformationJobObject 失败")
        self._handle = handle

    def assign(self, pid: int) -> bool:
        """把进程绑进 job。

        绑定之后该进程再 spawn 的任何后代都自动在同一个 job 里。

        Args:
            pid: 进程号。

        Returns:
            绑定成功返回 ``True``。
        """
        handle = self._handle
        if not handle:
            return False
        kernel32 = _kernel32()
        process = kernel32.OpenProcess(
            _PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid
        )
        if not process:
            return False
        try:
            return bool(kernel32.AssignProcessToJobObject(handle, process))
        finally:
            kernel32.CloseHandle(process)

    def terminate(self) -> None:
        """终止 job 里所有进程（含孙进程）。"""
        handle = self._handle
        if handle:
            _kernel32().TerminateJobObject(handle, 1)

    def close(self) -> None:
        """关掉 job 句柄（``KILL_ON_JOB_CLOSE`` 会顺带收尾残留进程）。"""
        handle, self._handle = self._handle, None
        if handle:
            _kernel32().CloseHandle(handle)


def create_job() -> WindowsJob | None:
    """建一个 :class:`WindowsJob`；非 Windows 或建不起来时返回 ``None``。"""
    if os.name != "nt":
        return None
    try:
        return WindowsJob()
    except OSError as exc:
        logger.warning("创建 Windows Job Object 失败，退回 taskkill：%s", exc)
        return None


# --------------------------------------------------------------- ctypes 定义


class _IoCounters(ctypes.Structure):
    """``IO_COUNTERS``。"""

    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _BasicLimitInformation(ctypes.Structure):
    """``JOBOBJECT_BASIC_LIMIT_INFORMATION``。"""

    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", ctypes.c_ulong),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_ulong),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_ulong),
        ("SchedulingClass", ctypes.c_ulong),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    """``JOBOBJECT_EXTENDED_LIMIT_INFORMATION``。"""

    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


_KERNEL32 = None


def _kernel32():
    """懒加载 ``kernel32`` 并设好函数签名（只在 Windows 上调用）。"""
    global _KERNEL32
    if _KERNEL32 is not None:
        return _KERNEL32
    windll = getattr(ctypes, "WinDLL", None)
    if windll is None:  # pragma: no cover - 非 Windows
        raise OSError("当前平台没有 WinDLL")
    kernel32 = windll("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.SetInformationJobObject.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_ulong,
    ]
    kernel32.SetInformationJobObject.restype = ctypes.c_int
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel32.TerminateJobObject.restype = ctypes.c_int
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    _KERNEL32 = kernel32
    return kernel32
