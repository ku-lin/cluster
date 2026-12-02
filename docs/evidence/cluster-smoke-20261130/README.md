# Cluster 旁路冒烟（3099）2026-11-30 17:35

## 旁路实例

- `3099` 已启动（独立 `DSH_HOME=S:\deepseek_harness\_router-audit-20261126\home-3099`，PID 52708），
  加载 `dsh-cluster-ui`，未动 3080/3081/3082。
- 三张截图（1440 宽，真实 18100 数据）：
  - `hosts-agents.png`：2/2 节点、23 能力；kali 行展开 9 个 agent；win 行 14 个。
  - `router-dialog.png`：Router 常驻栏展开，含 resources/prompts/sampling 与 mock 回显。
  - `settings.png`：连接信息（18100/.state/tls/win/token/state）、5 个工作区、2 节点。
- `capture-*.json` 含页面请求（`/cluster-ui/api/*` 200）与 console（唯一 404 仍是旁路实例
  `pin-session/pins`，不是 cluster）。

## 监听与状态

| 服务 | 状态 |
|---|---|
| 18100 控制面 | LISTEN，pid 36244；`quorum=1`、`peers=[]` |
| 17100 win-node | LISTEN，pid 36320 |
| 18150 UI 网关 | LISTEN，pid 18944 |
| 18110 UDP 指标 | `0.0.0.0:18110`，pid 36244 |
| 3099 旁路 | LISTEN，pid 52708 |

`/control/state` 摘要（`control-state-summary.json`）：
- nodes: kali-node(9 caps) + win-node(14 caps)，均 alive；
- `tasks=0`，无 in-flight；
- `metrics_channels`: **http=433（自 16:26 起未增长）**、udp=4286、udp_port=18110。

## TUN mesh：本次未通（如实）

- `ping 10.14.14.2` 1 次 → **Request timed out，100% loss**（`ping.txt`）。
- 原因：**Windows 侧 TUN 进程不在了**（`easytier-core` 无进程；Windows 没有 10.14.14.1 地址），
  Kali 侧 `tun0 10.14.14.2` 已在（本次还重启了 Kali VM 并跑 `l0-kali.sh`）。
- 尝试恢复 Windows TUN 时触发 UAC，但系统返回 **operation canceled by user**（17:46）；
  未再强推，未用非管理员方式硬凑。详见 `tun-status.txt`。
- 因此本次不能声称 “TUN mesh 仍通”。节点注册走 underlay，18100/UI/UDP 指标仍正常。

## 边界

- 3080 PID 6256 未动；3081/3082 未碰；`-1`/`-2`/`-5` 未改。
- 3099 保持运行，供查看。