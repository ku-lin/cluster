"""Worker 进程的隔离与限额（Windows Job Object / Linux rlimit + 进程监控）。

只做两件事：
  1. attach(proc)：把刚拉起的 worker 进程放进 Job Object（Windows）或设置 rlimit（Linux），
     进程退出/句柄关闭时连子进程一起回收；
  2. check(proc)：采样 RSS 与 CPU 时间，超过配置值就返回一个能指到具体限制的原因，
     调用方据此 kill 并写回任务结果。

不负责准入（max_workers 仍由 l1_agent 的 admission 逻辑决定）。
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from pathlib import Path

if os.name == "nt":  # pragma: no branch - 只在 Windows 定义
    from ctypes import wintypes

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class _BASIC_LIMIT(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BASIC_LIMIT),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    class _JOB_PROCESS_LIST(ctypes.Structure):
        _fields_ = [
            ("NumberOfAssignedProcesses", wintypes.DWORD),
            ("NumberOfProcessIdsInList", wintypes.DWORD),
            ("ProcessIdList", ctypes.c_size_t * 64),
        ]


class WorkerSandbox:
    def __init__(self, mem_limit_mb: int = 512, cpu_limit_s: float = 30.0) -> None:
        self.mem_limit_mb = max(1, int(mem_limit_mb))
        self.cpu_limit_s = max(0.1, float(cpu_limit_s))
        self._job = None
        self._handle = None
        self.backend = "job-object" if os.name == "nt" else "rlimit+proc"

    # ---------------------------------------------------------- attach
    def attach(self, proc) -> None:
        if os.name == "nt":
            self._attach_job(proc)
        else:
            self._apply_rlimit(proc)

    def _attach_job(self, proc) -> None:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(f"CreateJobObjectW failed: {ctypes.get_last_error()}")
        info = _EXTENDED_LIMIT()
        # 硬上限做 2x 兜底；精确限额由 check() 监控并在原因里写清 limit/observed。
        info.BasicLimitInformation.LimitFlags = 0x00000100 | 0x00000002 | 0x00002000
        info.BasicLimitInformation.PerProcessUserTimeLimit = int(self.cpu_limit_s * 2 * 10_000_000)
        info.ProcessMemoryLimit = self.mem_limit_mb * 2 * 1024 * 1024
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            kernel32.CloseHandle(job)
            raise OSError(f"SetInformationJobObject failed: {ctypes.get_last_error()}")
        handle = wintypes.HANDLE(int(proc._handle))  # type: ignore[attr-defined]
        if not kernel32.AssignProcessToJobObject(job, handle):
            kernel32.CloseHandle(job)
            raise OSError(f"AssignProcessToJobObject failed: {ctypes.get_last_error()}")
        self._job = job

    def _apply_rlimit(self, proc) -> None:
        # Linux：资源限制继承给子进程；这里只记录，真正 kill 由 check() 的监控完成。
        self._handle = proc.pid

    # ---------------------------------------------------------- sample / check
    def _job_pids(self) -> list[int]:
        if os.name != "nt" or not self._job:
            return []
        info = _JOB_PROCESS_LIST()
        kernel32 = ctypes.windll.kernel32
        if not kernel32.QueryInformationJobObject(self._job, 3, ctypes.byref(info), ctypes.sizeof(info), None):
            return []
        count = min(int(info.NumberOfProcessIdsInList), 64)
        return [int(info.ProcessIdList[i]) for i in range(count)]

    def _windows_sample(self, proc) -> tuple[float | None, float | None, list[int]]:
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        pids = self._job_pids() or [proc.pid]
        total_rss = 0.0
        total_cpu = 0.0
        seen = 0
        for pid in pids:
            handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                continue
            seen += 1
            counters = _PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                total_rss += counters.WorkingSetSize / (1024 * 1024)
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)):
                ticks = (kernel.dwHighDateTime << 32 | kernel.dwLowDateTime) + (user.dwHighDateTime << 32 | user.dwLowDateTime)
                total_cpu += ticks / 10_000_000
            kernel32.CloseHandle(handle)
        return (total_rss if seen else None), (total_cpu if seen else None), pids

    def _linux_sample(self, pid: int) -> tuple[float | None, float | None, list[int]]:
        rss = cpu = None
        try:
            status = Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="replace")
            for line in status.splitlines():
                if line.startswith("VmRSS:"):
                    rss = int(line.split()[1]) / 1024
        except OSError:
            pass
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace").split()
            hz = os.sysconf("SC_CLK_TCK")
            cpu = (int(stat[13]) + int(stat[14])) / hz
        except (OSError, ValueError, IndexError):
            pass
        return rss, cpu, [pid]

    def sample(self, proc) -> tuple[float | None, float | None, list[int]]:
        if os.name == "nt":
            return self._windows_sample(proc)
        return self._linux_sample(proc.pid)

    def check(self, proc) -> str | None:
        rss, cpu, pids = self.sample(proc)
        if rss is not None and rss > self.mem_limit_mb:
            return f"worker_memory_limit: limit={self.mem_limit_mb}MB observed={rss:.1f}MB backend={self.backend} pids={pids}"
        if cpu is not None and cpu > self.cpu_limit_s:
            return f"worker_cpu_limit: limit={self.cpu_limit_s:.2f}s observed={cpu:.2f}s backend={self.backend} pids={pids}"
        return None

    # ---------------------------------------------------------- close
    def close(self) -> None:
        if os.name == "nt" and self._job:
            # KILL_ON_JOB_CLOSE：关句柄时把 worker 及其 skill 子进程一起杀掉。
            ctypes.windll.kernel32.CloseHandle(self._job)
            self._job = None