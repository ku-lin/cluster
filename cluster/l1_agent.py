"""L1 Node Agent：指标采集、能力扫描/注册、worker 生命周期、本地 cap_router。

四件事（对应设计里的 ①②③④）：
  ① 指标采集器     -> 推到 L2 指标通道（control 的 /control/metrics）
  ② 能力管理器     -> 扫描 plugins/，把 CapabilityDescriptor 注册到 L3
  ③ Worker 管理器  -> 按准入拉起/回收 worker（每任务独立进程 + Job Object/rlimit 限额）
  ④ 本地 cap_router-> cap_id -> adapter 寻址（同一进程内 + /invoke 远端入口）
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

from . import httpjson, l0_network, task_workspace, winproc
from .httpjson import TLSOptions
from .l3_capability import Capability
from .l4_adapters import Adapter, load_plugins
from .metrics import MetricsCollector
from .policy import AdmissionPolicy, admission_ok
from .worker_sandbox import WorkerSandbox

ROOT = Path(__file__).resolve().parent.parent


class Worker:
    def __init__(self, task_id: str, worker_id: str | None = None) -> None:
        self.worker_id = worker_id or f"w-{uuid.uuid4().hex[:8]}"
        self.task_id = task_id
        self.status = "starting"
        self.started_at = time.time()
        self.ended_at: float | None = None
        self.cap_id: str | None = None
        self.error: str | None = None
        # 进程级隔离：pid / 限额 / 退出原因都要能对外复核。
        self.pid: int | None = None
        self.limits: dict = {}
        self.exit_reason: str | None = None
        self.proc: subprocess.Popen | None = None
        self.sandbox: WorkerSandbox | None = None
        self.last_cpu: float | None = None
        self.last_progress_at: float = self.started_at
        self.heartbeat_path: str | None = None
        self.last_hb: float = 0.0

    def to_dict(self) -> dict:
        return {
            "worker_id": self.worker_id,
            "task_id": self.task_id,
            "status": self.status,
            "cap_id": self.cap_id,
            "pid": self.pid,
            "limits": self.limits,
            "exit_reason": self.exit_reason,
            "last_progress_at": self.last_progress_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "elapsed_s": round((self.ended_at or time.time()) - self.started_at, 3),
            "error": self.error,
        }


def watchdog_decision(worker, cpu: float, hb_mtime: float, now: float,
                      stuck_s: float, max_s: float, pids: list[int] | None = None) -> str | None:
    """判断一个运行中的 worker 是否该被 watchdog 终止（纯逻辑，便于单测）。

    进展 = CPU 时间前进 >= 0.02s **或** 心跳文件 mtime 前进。
    只按 CPU 判会把「合法 sleep/等 I/O」误杀；只看心跳则真冻结检测不到。
    """
    pids = pids or []
    if worker.last_cpu is None:
        worker.last_cpu = cpu
        worker.last_progress_at = now
        worker.last_hb = max(worker.last_hb, hb_mtime)
        return None
    delta = cpu - worker.last_cpu
    worker.last_cpu = cpu
    hb_progress = hb_mtime > worker.last_hb
    if hb_progress:
        worker.last_hb = hb_mtime
    if delta >= 0.02 or hb_progress:
        worker.last_progress_at = now
    stuck_for = now - worker.last_progress_at
    if stuck_for >= stuck_s:
        return (
            f"watchdog_stuck: no_progress={stuck_for:.1f}s limit={stuck_s:.1f}s "
            f"pid={worker.pid} pids={pids} heartbeat_age={(now - hb_mtime) if hb_mtime else 'none'}"
        )
    if max_s and (now - worker.started_at) >= max_s:
        return (
            f"watchdog_runaway: wall={now - worker.started_at:.1f}s "
            f"limit={max_s:.1f}s pid={worker.pid}"
        )
    return None


class Agent:
    def __init__(
        self,
        node_id: str,
        host: str = "0.0.0.0",
        port: int = 17100,
        control_urls: list[str] | None = None,
        plugins_dir: str | Path | list[str] = "examples/plugins",
        tls: TLSOptions | None = None,
        token: str | None = None,
        policy: AdmissionPolicy | None = None,
        metrics_interval: float = 2.0,
        heartbeat_interval: float = 5.0,
        mesh_ip: str | None = None,
        data_dir: str = ".state",
        extra_urls: list[str] | None = None,
        worker_mem_mb: int = 512,
        worker_cpu_s: float = 30.0,
        worktree_base: str = ".state/worktrees",
        artifact_base: str = ".state/artifacts",
        watchdog_stuck_s: float = 30.0,
        watchdog_max_s: float = 0.0,
        metrics_udp: str | None = None,
        node_ttl: float = 15.0,
    ) -> None:
        self.node_id = node_id
        self.host = host
        self.port = port
        self.control_urls = [u.rstrip("/") for u in (control_urls or [])]
        self.plugins_dir = plugins_dir
        self.tls = tls
        self.token = token
        self.policy = policy or AdmissionPolicy()
        self.metrics_interval = metrics_interval
        self.heartbeat_interval = heartbeat_interval
        self.mesh_ip = mesh_ip
        self.extra_urls = [u.rstrip("/") for u in (extra_urls or [])]
        self.data_dir = Path(data_dir)
        self.worker_mem_mb = max(16, int(worker_mem_mb))
        # 实测（Kali）：worker 起 MCP 子进程时 glibc 会为每个线程建 64MB malloc arena，
        # 叠加后 VmPeak 超过预算就报 can't start new thread。修法：worker 进程设
        # MALLOC_ARENA_MAX=2 + 线程栈 512KB；预算下限设为 128MB（实测 96MB 可用、64MB 不可用）。
        if self.worker_mem_mb < 128:
            print(
                f"[{node_id}] warning: --worker-mem-mb={self.worker_mem_mb} 低于实测下限（128MB），"
                f"已钳制为 128MB；更小会在 worker 起 MCP 子进程时出现线程创建失败",
                flush=True,
            )
            self.worker_mem_mb = 128
        self.worker_cpu_s = max(0.2, float(worker_cpu_s))
        self.worktree_base = worktree_base
        self.artifact_base = artifact_base
        self.watchdog_stuck_s = max(1.0, float(watchdog_stuck_s))
        self.watchdog_max_s = max(0.0, float(watchdog_max_s))
        self.metrics_udp = metrics_udp.strip() if metrics_udp else None
        # 节点注册 TTL：控制面用它在掉线判死。默认 15s（5s 心跳下容忍 3 次丢包），
        # 需要更快发现掉线（验收/秒级接管）可调小；下限 3s，且必须 >= 2x 心跳周期 ——
        # TTL 短于心跳会让节点在「在线/离线」间闪烁，导致活节点的任务被误回收。
        self.node_ttl = max(3.0, float(node_ttl), self.heartbeat_interval * 2)

        self.collector = MetricsCollector()
        self.metrics: dict = {}
        self.adapters: list[Adapter] = []
        self.caps: list[Capability] = []
        self.plugin_errors: list[str] = []
        self.workers: dict[str, Worker] = {}
        self._workers_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._server: httpjson.Server | None = None
        self.started_at = time.time()

    # ---------------------------------------------------------- 生命周期
    @property
    def url(self) -> str:
        scheme = "https" if self.tls else "http"
        return f"{scheme}://{self.host}:{self.port}"

    def advertise_urls(self) -> list[str]:
        primary = [self.advertise_url()]
        for url in self.extra_urls:
            if url not in primary:
                primary.append(url)
        return primary

    def advertise_url(self) -> str:
        """注册到控制面的地址：优先 mesh IP（同行可达），否则用 host。"""
        scheme = "https" if self.tls else "http"
        host = self.mesh_ip or self.host
        return f"{scheme}://{host}:{self.port}"

    def start(self) -> "Agent":
        self._load_plugins()
        self.metrics = self._sample()  # 先采样一次，让第二个样本能算出速率
        self._server = httpjson.Server(self.host, self.port, self.dispatch, name=f"agent-{self.node_id}", tls=self.tls)
        self._server.start()
        self.port = self._server.port
        self._spawn(self._metrics_loop, "metrics")
        self._spawn(self._heartbeat_loop, "heartbeat")
        self._spawn(self._watchdog_loop, "watchdog")
        self._register(initial=True)
        return self

    def stop(self) -> None:
        self._stop.set()
        with self._workers_lock:
            for worker in self.workers.values():
                if worker.proc is not None and worker.proc.poll() is None:
                    worker.exit_reason = worker.exit_reason or "worker_stopped: agent stop"
                    worker.proc.kill()
                if worker.sandbox is not None:
                    worker.sandbox.close()
        for thread in self._threads:
            thread.join(timeout=3)
        if self._server is not None:
            self._server.stop()
        for adapter in self.adapters:
            adapter.close()

    def _spawn(self, target, name: str) -> None:
        thread = threading.Thread(target=target, name=f"{self.node_id}-{name}", daemon=True)
        thread.start()
        self._threads.append(thread)

    # ---------------------------------------------------------- 插件 / 能力
    def _load_plugins(self) -> None:
        roots = [self.plugins_dir] if isinstance(self.plugins_dir, (str, Path)) else list(self.plugins_dir)
        self.adapters = []
        self.plugin_errors = []
        for root in roots:
            adapters, errors = load_plugins(root)
            self.adapters.extend(adapters)
            self.plugin_errors.extend(errors)
        if os.environ.get("CLUSTER_WORKER_SELFTEST") == "1":
            from .l4_adapters import selftest_adapters

            self.adapters.extend(selftest_adapters())
        env = {"os": self.collector.node_os, "runtime": [f"python{sys_version()}"], "node_id": self.node_id}
        caps: list[Capability] = []
        for adapter in self.adapters:
            try:
                for cap in adapter.describe():
                    cap.node_id = self.node_id
                    cap.endpoint = f"agent://{self.node_id}/{cap.cap_id}"
                    problems = cap.validate()
                    if problems:
                        self.plugin_errors.append(f"{cap.cap_id}: {'; '.join(problems)}")
                        continue
                    if not cap.satisfies_env(env):
                        continue
                    caps.append(cap)
            except Exception as exc:  # noqa: BLE001 - 单个插件坏了不能拖垮 Agent
                self.plugin_errors.append(f"{adapter.name}: {type(exc).__name__}: {exc}")
        self.caps = caps

    def find_cap(self, query: dict | None) -> Capability | None:
        env = {"os": self.collector.node_os, "runtime": [f"python{sys_version()}"]}
        for cap in self.caps:
            if cap.matches(query, env):
                return cap
        return None

    def _adapter_for(self, cap: Capability) -> Adapter | None:
        for adapter in self.adapters:
            if adapter.kind == cap.kind and adapter.name == cap.name.split("/")[0]:
                return adapter
        return None

    def invoke_local(self, cap_id: str, args: dict, timeout: float = 30.0) -> dict:
        cap = next((c for c in self.caps if c.cap_id == cap_id), None)
        if cap is None:
            return {"ok": False, "output": None, "error": f"no such capability: {cap_id}", "elapsed_ms": 0}
        adapter = self._adapter_for(cap)
        if adapter is None:
            return {"ok": False, "output": None, "error": f"adapter missing for {cap_id}", "elapsed_ms": 0}
        return adapter.invoke(cap.tool, args, timeout)

    # ---------------------------------------------------------- 指标 / 心跳
    def _sample(self) -> dict:
        metrics = self.collector.sample()
        with self._workers_lock:
            active = sum(1 for w in self.workers.values() if w.status in ("starting", "running"))
        metrics.update(
            {
                "node_id": self.node_id,
                "workers": active,
                "max_workers": self.policy.max_workers,
                "mesh_ip": self.mesh_ip,
                "uptime_s": round(time.time() - self.started_at, 1),
            }
        )
        return metrics

    def _metrics_loop(self) -> None:
        while not self._stop.wait(self.metrics_interval):
            try:
                self.metrics = self._sample()
                self._push_metrics()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _heartbeat_loop(self) -> None:
        while not self._stop.wait(self.heartbeat_interval):
            try:
                self._register()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _watchdog_loop(self) -> None:
        """行为级看门狗：CPU 长时间无进展 -> 认为卡死；超总时限 -> 认为跑偏。"""
        while not self._stop.wait(1.0):
            now = time.time()
            with self._workers_lock:
                running = [w for w in self.workers.values() if w.status == "running" and w.proc is not None]
            for worker in running:
                proc = worker.proc
                if proc is None or proc.poll() is not None:
                    continue
                try:
                    rss, cpu, pids = worker.sandbox.sample(proc) if worker.sandbox else (None, None, [])
                except Exception:  # noqa: BLE001 - 采样失败下一轮再试
                    continue
                if cpu is None:
                    continue
                hb_mtime = 0.0
                if worker.heartbeat_path:
                    try:
                        hb_mtime = os.stat(worker.heartbeat_path).st_mtime
                    except OSError:
                        hb_mtime = 0.0
                reason = watchdog_decision(worker, cpu, hb_mtime, now,
                                           self.watchdog_stuck_s, self.watchdog_max_s, pids)
                if reason:
                    worker.exit_reason = reason
                    worker.error = reason
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    if worker.sandbox:
                        worker.sandbox.close()
                    print(f"[{self.node_id}] watchdog kill task={worker.task_id} worker={worker.worker_id}: {reason}", flush=True)
                    self._report_event(
                        {
                            "task": worker.task_id,
                            "event": "watchdog-killed",
                            "worker": worker.worker_id,
                            "node": self.node_id,
                            "reason": reason,
                            "ts": time.time(),
                        }
                    )

    def _report_event(self, event: dict) -> None:
        for control in self.control_urls:
            try:
                httpjson.request_json(f"{control}/control/events", event, timeout=4, token=self.token, tls=self.tls)
            except httpjson.HttpError as exc:
                print(f"[{self.node_id}] report event -> {control} failed: {exc}", flush=True)

    def _register(self, initial: bool = False) -> None:
        payload = {
            "node_id": self.node_id,
            "url": self.advertise_url(),
            "urls": self.advertise_urls(),
            "os": self.collector.node_os,
            "host": self.collector.cpu_count,
            "cpu_count": self.collector.cpu_count,
            "max_workers": self.policy.max_workers,
            "mesh_ip": self.mesh_ip,
            "caps": [cap.to_dict() for cap in self.caps],
            "plugin_errors": self.plugin_errors,
            "ttl": self.node_ttl,
        }
        for control in self.control_urls:
            try:
                httpjson.request_json(f"{control}/control/nodes", payload, timeout=5, token=self.token, tls=self.tls)
                if initial:
                    print(f"[{self.node_id}] registered to {control} with {len(self.caps)} caps")
            except httpjson.HttpError as exc:
                if initial:
                    print(f"[{self.node_id}] register to {control} failed: {exc}")

    def _push_metrics(self) -> None:
        payload = {"node_id": self.node_id, "metrics": self.metrics, "ttl": max(self.metrics_interval * 4, 12),
                   "sent_at": time.time()}
        if self.metrics_udp:
            host, _, port_text = self.metrics_udp.rpartition(":")
            if not host:
                print(f"[{self.node_id}] invalid --metrics-udp: {self.metrics_udp}", flush=True)
                return
            if self.token:
                payload["token"] = self.token
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.sendto(json.dumps(payload, ensure_ascii=False).encode("utf-8"), (host, int(port_text)))
            except (OSError, ValueError) as exc:
                print(f"[{self.node_id}] udp metrics failed: {exc}", flush=True)
            return
        for control in self.control_urls:
            try:
                httpjson.request_json(f"{control}/control/metrics", payload, timeout=4, token=self.token, tls=self.tls)
            except httpjson.HttpError:
                continue

    def _report_result(self, task_id: str, result: dict) -> None:
        payload = {"node_id": self.node_id, **result}
        for control in self.control_urls:
            try:
                resp = httpjson.request_json(
                    f"{control}/control/tasks/{task_id}/result", payload, timeout=6, token=self.token, tls=self.tls
                )
                if resp.get("ok"):
                    return
                print(f"[{self.node_id}] report {task_id} -> {control}: {resp.get('error')}", flush=True)
            except httpjson.HttpError as exc:
                print(f"[{self.node_id}] report {task_id} -> {control} failed: {exc}", flush=True)

    # ---------------------------------------------------------- 任务执行
    def submit_task(self, task: dict) -> dict:
        """Router 调用入口：本地二次准入 + 拉起一个 worker。"""
        ok, reason = admission_ok(self.metrics, self.policy)
        if not ok:
            return {"accepted": False, "reason": f"local admission: {reason}", "node_id": self.node_id}
        task_id = str(task.get("id") or f"t-{uuid.uuid4().hex[:8]}")
        cap = self.find_cap(task.get("required_caps"))
        if cap is None:
            return {"accepted": False, "reason": f"no capability matches {task.get('required_caps')}", "node_id": self.node_id}
        worker = Worker(task_id)
        worker.cap_id = cap.cap_id
        worker.status = "running"
        with self._workers_lock:
            self.workers[worker.worker_id] = worker
        thread = threading.Thread(
            target=self._run_task,
            args=(worker, cap, task),
            name=f"worker-{worker.worker_id}",
            daemon=True,
        )
        thread.start()
        return {"accepted": True, "worker_id": worker.worker_id, "cap_id": cap.cap_id, "node_id": self.node_id}

    def _run_task(self, worker: Worker, cap: Capability, task: dict) -> None:
        timeout = float(task.get("timeout", 30))
        started = time.time()
        roots = [self.plugins_dir] if isinstance(self.plugins_dir, (str, Path)) else list(self.plugins_dir)
        result_path = (self.data_dir / "tmp" / f"{worker.task_id}-{worker.worker_id}.json").resolve()
        input_data = task.get("input") or {}
        workspace_meta = None
        task_cwd = str(ROOT)
        if input_data.get("workspace_repo"):
            try:
                workspace_meta = task_workspace.prepare(
                    input_data["workspace_repo"],
                    worker.task_id,
                    base_ref=str(input_data.get("base_ref") or "HEAD"),
                    worktree_base=self.worktree_base,
                    artifact_base=str(input_data.get("artifact_dir") or self.artifact_base),
                )
                task_cwd = workspace_meta["worktree"]
            except Exception as exc:  # noqa: BLE001 - worktree 准备失败必须失败任务，不能回落到主仓库
                worker.status = "failed"
                worker.ended_at = time.time()
                worker.error = f"task_workspace: {exc}"
                payload = {
                    "status": "failed", "task_id": worker.task_id, "worker_id": worker.worker_id,
                    "cap_id": cap.cap_id, "output": None, "error": worker.error,
                    "elapsed_ms": round((time.time() - started) * 1000, 1),
                }
                print(f"[{self.node_id}] task {worker.task_id} failed {worker.error}", flush=True)
                self._report_result(worker.task_id, payload)
                return
        request = {
            "plugins": [str(root) for root in roots],
            "cap_id": cap.cap_id,
            "args": input_data,
            "timeout": timeout,
            "result_path": str(result_path),
            "heartbeat_path": str(result_path) + ".hb",
            "cwd": task_cwd,
            "workspace": workspace_meta,
        }
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["CLUSTER_WORKER_MEM_MB"] = str(self.worker_mem_mb)
        env["CLUSTER_WORKER_CPU_S"] = str(self.worker_cpu_s)
        # glibc 每个线程默认一个 64MB malloc arena；在 RLIMIT_AS 下会把预算吃穿，
        # 表现为 can't start new thread。限制 arena 数量（Linux 生效，Windows 忽略）。
        env["MALLOC_ARENA_MAX"] = "2"
        if workspace_meta:
            env["CLUSTER_TASK_CWD"] = task_cwd
            env["CLUSTER_ARTIFACT_DIR"] = workspace_meta["artifact_dir"]
        worker.limits = {
            "mem_mb": self.worker_mem_mb,
            "cpu_s": self.worker_cpu_s,
            "wall_s": round(timeout + 10, 1),
            "backend": "job-object" if os.name == "nt" else "rlimit",
        }
        worker.heartbeat_path = str(result_path) + ".hb"
        proc: subprocess.Popen | None = None
        stdout = stderr = ""
        try:
            proc = subprocess.Popen(
                [sys.executable, "-m", "cluster.worker_runner"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(ROOT),
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
                **winproc.hidden_kwargs(),
            )
            worker.proc = proc
            worker.pid = proc.pid
            worker.status = "running"
            sandbox = WorkerSandbox(self.worker_mem_mb, self.worker_cpu_s)
            worker.sandbox = sandbox
            try:
                sandbox.attach(proc)
            except Exception as exc:  # noqa: BLE001 - 限额附加失败必须失败任务，不能静默降级
                worker.exit_reason = f"worker_sandbox_error: {type(exc).__name__}: {exc}"
                proc.kill()
            if proc.stdin is not None:
                try:
                    proc.stdin.write(json.dumps(request, ensure_ascii=False))
                    proc.stdin.close()
                except (BrokenPipeError, OSError):
                    pass
            while proc.poll() is None:
                time.sleep(0.2)
                if worker.exit_reason:
                    break
                reason = sandbox.check(proc)
                if reason:
                    worker.exit_reason = reason
                    proc.kill()
                    break
                if time.time() - started > timeout + 10:
                    worker.exit_reason = f"worker_wall_timeout: limit={timeout + 10:.1f}s"
                    proc.kill()
                    break
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            if proc.stdout is not None:
                stdout = proc.stdout.read()
                proc.stdout.close()
            if proc.stderr is not None:
                stderr = proc.stderr.read()
                proc.stderr.close()
        finally:
            if proc is not None:
                sandbox = worker.sandbox
                if sandbox is not None:
                    sandbox.close()
                worker.proc = None
            try:
                Path(str(result_path) + ".hb").unlink(missing_ok=True)
            except OSError:
                pass

        payload: dict = {
            "status": "failed",
            "task_id": worker.task_id,
            "worker_id": worker.worker_id,
            "worker_pid": worker.pid,
            "limits": worker.limits,
            "exit_reason": worker.exit_reason,
            "cap_id": cap.cap_id,
            "workspace": workspace_meta,
            "output": None,
            "error": None,
            "elapsed_ms": round((time.time() - started) * 1000, 1),
        }
        result = None
        if result_path.exists():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                payload["error"] = f"worker_result_parse: {exc}"
        if worker.exit_reason:
            payload["error"] = worker.exit_reason
        elif result is None:
            payload["error"] = f"worker_no_result: exit={proc.returncode if proc else '?'} stderr={stderr[-800:]}"
        else:
            payload.update(
                {
                    "status": "done" if result.get("ok") else "failed",
                    "output": result.get("output"),
                    "error": result.get("error"),
                    "elapsed_ms": result.get("elapsed_ms", payload["elapsed_ms"]),
                    "worker_pid": result.get("pid", worker.pid),
                    "limits": result.get("limits", worker.limits),
                }
            )
        # Linux 的 rlimit 由内核直接执行，不经过 WorkerSandbox.check()：
        # 把内核行为翻译成能指到具体限制值的原因，避免只剩 "exit=-24" / "MemoryError"。
        rc = proc.returncode if proc is not None else None
        sigxcpu = getattr(signal, "SIGXCPU", None)  # Windows 没有 SIGXCPU
        if not worker.exit_reason and sigxcpu is not None and rc == -sigxcpu:
            worker.exit_reason = (
                f"worker_cpu_limit: limit={self.worker_cpu_s:.2f}s observed>=limit signal=SIGXCPU backend=rlimit"
            )
            payload["error"] = worker.exit_reason
        elif not worker.exit_reason and "MemoryError" in str(payload.get("error") or ""):
            worker.exit_reason = (
                f"worker_memory_limit: limit={self.worker_mem_mb}MB signal=MemoryError backend=rlimit"
            )
            payload["error"] = worker.exit_reason
        payload["exit_reason"] = worker.exit_reason
        worker.status = "done" if payload["status"] == "done" else "failed"
        worker.ended_at = time.time()
        worker.error = payload.get("error")
        print(
            f"[{self.node_id}] task {worker.task_id} {worker.status} cap={cap.cap_id} "
            f"worker={worker.worker_id} pid={worker.pid} ms={payload.get('elapsed_ms')} "
            f"limits={worker.limits} exit_reason={worker.exit_reason} error={payload.get('error')}",
            flush=True,
        )
        self._report_result(worker.task_id, payload)

    # ---------------------------------------------------------- HTTP
    def dispatch(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        path = path.split("?")[0]
        if method == "GET" and path in ("/health", "/"):
            return 200, {
                "node_id": self.node_id,
                "status": "ok",
                "os": self.collector.node_os,
                "mesh_ip": self.mesh_ip,
                "caps": len(self.caps),
                "workers": len(self.workers),
                "uptime_s": round(time.time() - self.started_at, 1),
            }
        if method == "GET" and path == "/metrics":
            return 200, {"node_id": self.node_id, "metrics": self.metrics, "policy": self.policy.to_dict()}
        if method == "GET" and path == "/caps":
            return 200, {"node_id": self.node_id, "caps": [c.to_dict() for c in self.caps], "errors": self.plugin_errors}
        if method == "GET" and path == "/workers":
            with self._workers_lock:
                return 200, {"node_id": self.node_id, "workers": [w.to_dict() for w in self.workers.values()]}
        if method == "POST" and path == "/invoke":
            body = body or {}
            cap_id = str(body.get("cap_id", ""))
            started = time.time()
            result = self.invoke_local(cap_id, body.get("args") or {}, float(body.get("timeout", 30)))
            print(f"[{self.node_id}] invoke {cap_id} ok={bool(result.get('ok'))} ms={round((time.time()-started)*1000,1)} error={result.get('error')}")
            return 200, result
        if method == "POST" and path == "/tasks":
            return 200, self.submit_task(body or {})
        if method == "PUT" and path == "/plugins/reload":
            self._load_plugins()
            return 200, {"caps": len(self.caps), "errors": self.plugin_errors}
        return 404, {"error": f"no route {method} {path}"}

    # ---------------------------------------------------------- 证据
    def state(self) -> dict:
        return {
            "node_id": self.node_id,
            "url": self.advertise_url(),
            "urls": self.advertise_urls(),
            "os": self.collector.node_os,
            "mesh_ip": self.mesh_ip,
            "metrics": self.metrics,
            "policy": self.policy.to_dict(),
            "caps": [c.to_dict() for c in self.caps],
            "plugin_errors": self.plugin_errors,
            "workers": [w.to_dict() for w in self.workers.values()],
        }


def sys_version() -> str:
    import sys

    return f"{sys.version_info.major}.{sys.version_info.minor}"


def main(argv: list[str] | None = None) -> int:  # 便于 `python -m cluster.l1_agent`
    from .cli import main as cli_main

    return cli_main(["agent", *(argv or [])])
