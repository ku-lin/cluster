# CLUSTER-13 真 18100 UDP 指标端点复验（2026-11-30）

## 拓扑

- 18100 已重启（用户批准；3080 未动），启动命令：
  `python -u -m cluster control --node-id win-router --port 18100 --metrics-udp-port 18110 --tls-dir .state\tls --cert-name win`
- 单副本 quorum=1，peers=[]；UDP 18110 监听 `0.0.0.0:18110`（pid 36244）。
- win-node/kali-node 仍走 HTTP 指标（未重启 17100/Kali），HTTP 计数在增长。
- 临时 `udp18100-node`（17610）带 `--metrics-udp 127.0.0.1:18110`，只发 UDP。

## 实测

- `metrics_channels`: **http=36（旧节点 HTTP），udp=2（udp18100-node）**，`udp_port=18110`。
- UDP-only 节点 `udp18100-node` 指标正常：cpu 22.1%，`channel_latency_ms=0.5`。
- 控制面日志含 `metrics udp listening on 0.0.0.0:18110`（`control-log.txt`）。
- UDP listener：`0.0.0.0:18110 pid 36244`（`udp-listener.txt`）。

## 说明

- 真 18100 上 `http` 不为 0，是因为 win-node/kali-node 还没切到 UDP；临时 UDP 节点已证明
  “UDP-only Agent 不产生 `/control/metrics` HTTP 请求”。要全量 http=0，需要把 17100/Kali
  Agent 也带 `--metrics-udp` 重启（本轮按要求保留 17100，不动）。
- 纯 UDP 通道的“http=0”对照在临时控制面 18320 的 `cluster-13/20261130T074502Z` 里。
- 临时 udp18100-node 已停；18100 保持单副本 + UDP 18110。