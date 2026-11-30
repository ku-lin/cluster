# CLUSTER-7 worker 隔离验收（2026-11-30）

## 口径（已按 Router 批准）

- 粒度：**每任务一个独立 OS 进程**（`python -m cluster.worker_runner`），不是线程池线程。
- Windows：Job Object（内存/CPU 2x 硬兜底 + kill-on-job-close），父进程每 0.2s 采样 RSS/CPU，按配置值精确 kill 并写原因。
- Linux：worker_runner 启动时 `RLIMIT_AS` / `RLIMIT_CPU`（本机是 Windows，Linux 路径未实测）。
- `max_workers` / 准入逻辑**未改**：`cluster/policy.py` 与 `admission_ok` 的 diff 为空。

## 实测

环境：`selftest-node`（临时 Agent，端口 17200，`--worker-mem-mb 64 --worker-cpu-s 2`，`CLUSTER_WORKER_SELFTEST=1`），同一控制面 18100。

| 项 | 结果 | 证据 |
|---|---|---|
| 每任务独立 pid | `/workers` 同时出现两个 running，pid 66496 / 54496，任务 t-4fc12244 / t-5b2fd716 | `cl7-two-workers.json`、`cl7-two-responses.json` |
| 内存超限 failed | `worker_memory_limit: limit=64MB observed=69.6MB backend=job-object`，任务 t-e3760869；复测 `observed=69.5MB ... pids=[55460,49488]`（Job 内 worker + 子进程一起采样） | `cl7-memhog-response.json`、`cl7-memhog-task.json`、`cl7-memhog2-response.json` |
| CPU 超限 failed | `worker_cpu_limit: limit=2.00s observed=2.14s backend=job-object`，任务 t-7aed6ecf | `cl7-cpuhog-response.json` |
| 正常任务不受影响 | 10MB/hold 8s 任务 t-9404a123 done，pid 61912 | `cl7-long-memhog-response.json` |
| 任务结束无残留 | 5 个 worker pid（63184/61912/58908/66496/54496）全部 `gone`（实测 `Get-Process`，不是等 GC/超时） | `worker-pids-after.txt`、`workers-final.json` |
| `/workers` 暴露限额 | 每条含 pid、limits `{mem_mb:64,cpu_s:2.0,wall_s:40,backend:job-object}`、exit_reason | `cl7-workers-running.json`、`workers-final.json` |
| 准入未动 | `git diff -- cluster/policy.py` 为空；46 tests OK；selfcheck 9/9（含准入 PASS） | `admission-unchanged.txt`、`limits.txt` |

## 复现

```powershell
$env:CLUSTER_WORKER_SELFTEST="1"
python -m cluster agent --node-id selftest-node --port 17200 `
  --control https://127.0.0.1:18100 --tls-dir .state/tls --cert-name win `
  --plugins examples/plugins --worker-mem-mb 64 --worker-cpu-s 2
# 另一终端 / Router：
# run skill:selftest-memhog@1.0.0 {"mb":256,"hold_s":5}
# run skill:selftest-cpuhog@1.0.0 {"s":10}
```

## 已知限制

- 本机只实测了 Windows Job Object；Linux `rlimit` 分支未跑。
- 不是容器级隔离：没有独立根文件系统/网络命名空间；MCP/技能子进程仍在同一 Job 内受内存/CPU 限额。
- Job Object 的内存/CPU 硬上限是配置值的 2 倍兜底；精确限额由父进程 0.2s 采样并 kill，原因里写的就是配置值。
- `worker_runner` 每个任务重新加载插件（MCP 子进程会重启）；这是正确性优先的取舍，后续可做常驻池。