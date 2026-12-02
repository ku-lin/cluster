"""单任务 worker 进程：在独立进程里加载插件并调用一个能力。

父 Agent 通过 stdin 传 JSON，结果写到 result_path（避免插件 stdout 污染）。
Linux 会在本进程启动时设置 RLIMIT_AS / RLIMIT_CPU；Windows 的硬上限由父进程的 Job Object 负责。
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

if os.name != "nt":
    import resource
else:  # Windows 的限额由父进程 Job Object 负责
    resource = None  # type: ignore[assignment]


def _apply_rlimit() -> dict:
    if os.name == "nt":
        return {"backend": "job-object (parent)"}
    mem_mb = int(os.environ.get("CLUSTER_WORKER_MEM_MB", "512"))
    cpu_s = float(os.environ.get("CLUSTER_WORKER_CPU_S", "30"))
    try:
        resource.setrlimit(resource.RLIMIT_AS, (mem_mb * 1024 * 1024, mem_mb * 1024 * 1024))
    except (ValueError, OSError):
        pass
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (int(cpu_s), int(cpu_s) + 1))
    except (ValueError, OSError):
        pass
    return {"backend": "rlimit", "mem_mb": mem_mb, "cpu_s": cpu_s}


def _shrink_thread_stack() -> int:
    """把新线程的栈从默认 8MB 降到 512KB。

    RLIMIT_AS 计的是虚拟内存：MCP 适配器每个 server 会起 2 个读线程，
    8MB 栈 × N 直接吃掉小预算，表现为 `can't start new thread` 或 MemoryError。
    这些线程只做 JSON-RPC 读写，512KB 足够。
    """
    try:
        threading.stack_size(512 * 1024)
        return int(threading.stack_size())
    except (ValueError, RuntimeError):
        return 0


def _start_heartbeat(path: Path):
    """每 0.5s 刷新一次心跳文件；父进程 watchdog 用它的 mtime 区分
    「任务在合法地 sleep」和「进程真的卡死/被挂起」。"""
    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(0.5):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(str(time.time()), encoding="ascii")
                tmp.replace(path)
            except OSError:
                pass

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(time.time()), encoding="ascii")
    except OSError:
        pass
    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    return stop


def main() -> int:
    stack = _shrink_thread_stack()
    request = json.loads(sys.stdin.read() or "{}")
    result_path = Path(request.get("result_path") or "")
    heartbeat_path = Path(request.get("heartbeat_path") or (str(result_path) + ".hb"))
    hb_stop = _start_heartbeat(heartbeat_path)
    cwd = request.get("cwd")
    if cwd and Path(cwd).exists():
        os.chdir(cwd)
    if request.get("workspace"):
        os.environ["CLUSTER_TASK_CWD"] = str(Path.cwd())
    limits = _apply_rlimit()
    limits["thread_stack_kb"] = stack // 1024
    payload: dict = {"ok": False, "output": None, "error": None, "elapsed_ms": 0, "limits": limits, "pid": os.getpid(), "cwd": str(Path.cwd()), "workspace": request.get("workspace")}
    try:
        from .l4_adapters import load_plugins, selftest_adapters

        adapters = []
        errors = []
        for root in request.get("plugins") or []:
            loaded, problems = load_plugins(root)
            adapters.extend(loaded)
            errors.extend(problems)
        if os.environ.get("CLUSTER_WORKER_SELFTEST") == "1":
            adapters.extend(selftest_adapters())
        cap_id = str(request.get("cap_id") or "")
        args = request.get("args") or {}
        timeout = float(request.get("timeout") or 30)
        found = None
        for adapter in adapters:
            for cap in adapter.describe():
                if cap.cap_id == cap_id:
                    found = (adapter, cap)
                    break
            if found:
                break
        if found is None:
            payload["error"] = f"worker_runner: capability not found: {cap_id}; plugin_errors={errors[:3]}"
        else:
            adapter, cap = found
            result = adapter.invoke(cap.tool, args, timeout)
            payload.update(
                {
                    "ok": bool(result.get("ok")),
                    "output": result.get("output"),
                    "error": result.get("error"),
                    "elapsed_ms": result.get("elapsed_ms", 0),
                }
            )
        for adapter in adapters:
            try:
                adapter.close()
            except Exception:  # noqa: BLE001
                pass
    except BaseException as exc:  # noqa: BLE001 - 进程边界必须把错误写回文件
        payload["error"] = f"{type(exc).__name__}: {exc}"
        payload["traceback"] = traceback.format_exc()[-2000:]
    if result_path:
        result_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = result_path.with_suffix(result_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(result_path)
    hb_stop.set()
    try:
        heartbeat_path.unlink(missing_ok=True)
    except OSError:
        pass
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())