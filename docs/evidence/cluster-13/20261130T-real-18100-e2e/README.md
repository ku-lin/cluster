# CLUSTER-13 端到端 UDP 指标（真 18100 + win/kali 双节点）2026-11-30

## 前置

- 重启前 `/control/state` 无 running/claimed/queued；同步无 running run。
- 18100 已单副本 + `--metrics-udp-port 18110`（pid 36244）。
- 重启前 `metrics_channels.http=342`（旧 win/kali 还走 HTTP），udp 仅来自临时节点。

## 重启 Agent（按要求只动 cluster）

- win-node 17100 重启，命令加 `--metrics-udp 127.0.0.1:18110`（pid 36320，`agent-commands.txt`）。
- Kali 先同步 `cluster/*.py`（含 `winproc.py`），再重启：
  `python3 -u -m cluster agent ... --metrics-udp 192.168.70.1:18110`（pid 10497）。
- 第一次 Kali 启动因漏拷 `winproc.py` 失败（未硬凑），补齐后按原方式启动成功；过程如实保留。

## 结果（重启后双节点都走 UDP）

`metrics-channels-before-after.json`：

| 时刻 | http | udp | kali latency | win latency |
|---|---|---|---|---|
| t0 | **433** | 263 | 0.8ms | 0.8ms |
| t0+6s | **433** | 269 | 0.6ms | 0.5ms |

- **http 不再增长**（433 → 433）；udp 每 2s 采样 ×2 节点，6s +6，符合预期。
- 两个节点 `channel_latency_ms` 0.5–0.8ms。
- `/control/state` 节点指标正常：cpu/mem/net/workers 都有值（`control-state-after.json`）。

## 证据

`preflight-control-state.json`（重启前无 in-flight）、`agent-commands.txt`、`agent`/`control` 日志、
`udp-listener.txt`（0.0.0.0:18110 pid 36244）、`metrics-channels-before-after.json`。

## 说明

- 18100 的 `http=433` 是历史累计值（重启前旧节点发的），不会归零；关键是重启后 6s 内**不再增长**。
- 17100 与 Kali agent 现在都带 `--metrics-udp`；18100 单副本、quorum=1、UDP 18110。
- 3080 未动。