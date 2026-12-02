# 修复 C：watchdog 误杀「长 sleep」的合法任务

## 现象（修复前）

`cluster-9` 的判据只有「CPU 无进展」。所以一个**合法但长时间 sleep/等 I/O** 的任务
（测试用 `selftest-stuck` 纯 sleep）在阈值（默认 30s，测试设 3s）后被当成卡死杀掉：
`cluster-9/20261130T074252Z/stuck-task.json`
→ `watchdog_stuck: no_cpu_progress=3.0s limit=3.0s pid=66664`，任务被误判为 failed。

## 修法

给 worker 加**进程内心跳**，watchdog 只把「CPU 无进展 **且** 心跳也停了」判为卡死：

| 位置 | 改动 |
|---|---|
| `cluster/worker_runner.py` | 启动即起一个 daemon 线程，每 0.5s 原子刷新 `<result>.hb`（写临时文件再 replace）；结束时删除 |
| `cluster/l4_adapters.py` | 新增测试能力 `selftest-deadlock`：整个进程 `SIGSTOP`（心跳随之停止），用来验证「真冻结仍会被杀」 |
| `cluster/l1_agent.py` | `Worker` 记录 `heartbeat_path` / `last_hb`；watchdog 把「心跳 mtime 前进」也算进展；reason 改为 `no_progress=... heartbeat_age=...` |

> sleep 的任务心跳线程照常跑 → 不杀；被 `SIGSTOP` / 真死锁的任务心跳停 → 照杀。

## 验证（Kali，k2-tiny，`--watchdog-stuck-s 3`）

| 场景 | 结果 | 说明 |
|---|---|---|
| `selftest-stuck s=8`（合法长 sleep） | **done**，8.9s（`elapsed_ms 8000`） | 修复前 4s 就被杀 |
| `selftest-deadlock`（SIGSTOP 真冻结） | **failed**，5.3s，reason `watchdog_stuck: no_progress=3.0s ... heartbeat_age=4.91` | 仍能被检测并终止 |
| `selftest-cpuhog s=2`（正常） | done | 不受影响 |

原始结果：`verify-c.json`（其中 `stuck_events_after_sleep` 的两条是修复前旧进程留下的历史事件）。

仓库回归：`46 tests OK`；`selfcheck 9/9`。

## 说明

- 判据变成「CPU 与心跳双停」，仍然**不是**应用层语义（跑偏/输出错误仍检测不到）。
- 心跳是文件写入（0.5s 一次，很小），worker 结束即删；不影响资源限额。
- Windows Job Object 路径同样适用（心跳与平台无关）。
