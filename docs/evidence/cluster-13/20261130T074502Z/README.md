# CLUSTER-13 指标通道分离验收（2026-11-30）

## 实现

- 控制面新增独立 UDP 指标入口：`--metrics-udp-port 18310`（0=关闭）；
  `ControlNode._udp_metrics_loop` 收 JSON 包（node_id/metrics/ttl/sent_at/token），走同一个
  `put_metrics`，不占控制面 HTTP。
- Agent 新增 `--metrics-udp host:port`：给了就只走 UDP，**不再 POST `/control/metrics`**；
  HTTP 仅作为未配置时的旧路径。
- 控制面 `/control/state` 暴露 `metrics_channels={http:N, udp:N, udp_port}` 与每条指标的
  `sent_at/received_at/channel_latency_ms`。

## 实测（临时控制面 18320 + udp-node 17402）

- 控制面 `metrics_channels`: **http=0，udp=110**；UDP listener `0.0.0.0:18310`（`udp-listener.txt`）。
- Agent 只发 UDP；控制面 HTTP `/control/metrics` 计数保持 0（`control-state.json`）。
- 指标端到端通道延迟：**0.6ms**（`received_at - sent_at`；同一 JSON 里还有 0.4ms 的采样）。
- 节点指标正常更新：cpu/mem/net/workers 都有值；`control-log.txt` 有
  `metrics udp listening on 0.0.0.0:18310`。

## 限制

- UDP 不带 mTLS；用 control token 做简单校验（无 token 时依赖回环/内网边界）。
- 没有丢包重传/序列号；UDP 丢一包就等下一个采样周期。
- 未做 NATS 等持久通道；当前是单播 UDP。
- 只测 Windows 本机；跨机/跨 mesh 未压测。