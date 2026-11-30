# CLUSTER-9 Watchdog（行为级）验收（2026-11-30）

## 实现

- Node Agent 增加 `watchdog` 线程：每秒采样每个 running worker 的 CPU 时间。
- `watchdog_stuck_s`（默认 30s）：CPU 连续无进展超过阈值 → kill worker，`exit_reason` 写入
  `watchdog_stuck: no_cpu_progress=... limit=... pid=... pids=[...]`。
- `watchdog_max_s`：单任务 wall 上限，超时 → `watchdog_runaway`（本次测试未触发）。
- 事件通过 `POST /control/events` 写入控制面 `dispatch_log`（task/event/worker/node/reason/ts）。
- 正常有 CPU 进展的任务不触发。

## 实测（临时 watchdog 控制面 18300 + watchdog-node2，阈值 3s）

- 卡死任务 `t-e4c5489a`（`selftest-stuck s=60`，纯 sleep 无 CPU）：
  - status=failed，`watchdog_stuck: no_cpu_progress=3.0s limit=3.0s pid=66664 pids=[66664, 49740]`；
  - 从提交到 failed 约 **4.2s**（3s 阈值 + 采样/回收）；
  - `dispatch_log` 出现 `{"task":"t-e4c5489a","event":"watchdog-killed","worker":"w-cacf4aeb","node":"watchdog-node2","reason":"...","ts":...}`。
- 未卡死对照 `t-b3b7c8a9`（`selftest-cpuhog s=2`，CPU 持续进展）：
  - status=done，output `{"busy_s":2.0,"iterations":27044854}`，未被误杀。
- 被 kill 的 worker pid 66664 / 49740 实测 `Get-Process` = `gone`。

证据：`stuck-task.json`、`cpu-task.json`、`dispatch-events.json`、`agent-watchdog-log.txt`、
`control-log.txt`、`worker-pids-after.txt`、`stuck-submit.txt`、`cpu-submit.txt`。

## 限制

- 判据是“CPU 无进展”，不是应用层心跳；一个合法但长时间 sleep 的任务也会被判卡死
  （阈值可配，默认 30s）。
- 未做“跑偏”语义检测（如输出与期望不符）；只支持 wall 上限的 runaway。
- 本机 Windows 实测；Linux 同一代码路径，未单独跑。