# 残留项判真伪与处置（2026-12-02）

任务板本身 14/14 done；本文件只处理「14 条之外」的环境 / 脚本 / UI / 文档残留，
逐项判定为 **真缺口（已修）**、**环境状态** 或 **已知问题（不修）**。

## 一、真缺口 → 本轮已修并验证

| # | 残留 | 判定依据 | 处置 | 验证 |
|---|---|---|---|---|
| 1 | `wssync.retry` 在「partial + 有节点不可达」时返回 400 | Kali 3 节点场景 kill 1 节点后 run=partial，retry HTTP 400 | `wssync.retry` 改为「任一节点非 ready（或指定节点非 ready）即带新清单重跑」 | `verify-3-fixes.json → retry_after_partial`：200，新 run `sync-c16ff882` done，parent_run 指向旧 run |
| 2 | Linux 限额失败原因不点名限制值 | Kali 上 `MemoryError: ` / `worker_no_result: exit=-24`（SIGXCPU） | `l1_agent` 把 SIGXCPU/MemoryError 翻译为带 limit 的 reason | `verify-3-fixes.json → mem_limit_fixed / cpu_limit_fixed`：`limit=128MB signal=MemoryError backend=rlimit`、`limit=3.00s signal=SIGXCPU backend=rlimit` |
| 3 | 启动脚本无法开启 UDP 指标通道 | `node-win.ps1`、`node-kali.sh` 无相关参数 | 新增可选 `-MetricsUdpPort`/`-MetricsUdp`、`CONTROL_METRICS_UDP_PORT`/`AGENT_METRICS_UDP`（不传行为不变） | Windows 实跑脚本：agent 以 `metrics 127.0.0.1:18110` 启动，`http=0 / udp` 增长；Kali `bash -n` 通过 |
| 4 | `node-win.ps1` 固定带 peer，无法单副本启动（quorum 变 2，认领失败） | 脚本在无对端时仍 `--peers` | 新增 `-SingleReplica`（PeerControl 置空则不加 --peers） | 实跑 `-SingleReplica`：`quorum=1`、`peers=[]`、18100/17100/18150/18110 均正常 |

## 二、环境状态（不是任务/代码缺口）

| # | 项 | 现状 | 说明 |
|---|---|---|---|
| 5 | Windows TUN | 不可用：`easytier-core` 不在、无 `10.14.14.1` | 需一次管理员/UAC；用户要求不自动触发。CLUSTER-6 任务仍 done（当时实测通过） |
| 6 | Kali TUN | 重启后未恢复，无 `10.14.14.2` | 本次 Kali 验证全程走 underlay `192.168.70.145` / 回环，结论不受影响 |
| 7 | 关机后不自启 | 宿主 18100/17100/18150/18110 与 3099 在重启后均为停止状态 | 本轮已手工恢复（脚本 + 独立 DSH_HOME）。**下一步建议**：注册 Windows 服务或计划任务（未做） |

## 三、已知问题（不修，记录在案）

| # | 项 | 证据 | 备注 |
|---|---|---|---|
| 8 | MCP 偶发 `can't start new thread` | `verify-2-mcp-concurrency.json → mcp_resources_list_retries`：1 次失败后 3/3 成功 | 不可稳定复现；暂不改线程模型 |
| 9 | 3 副本 kill 1 后单次 ~40s pending | `cluster-10/20261130T-real-18100/KNOWN-ISSUE.md` | 按要求不修副本逻辑 |
| 10 | Watchdog 会把「长时间无 CPU 进展」的合法任务判卡死 | `cluster-9/20261130T074252Z/README.md` 限制段 | 阈值可配（默认 30s） |
| 11 | `-11` sampling 是显式 mock host | `cluster-11/.../cl11-sampling.json`（`cluster-mock-sampling:`） | 定性不变，不是真实模型 |
| 12 | 跨机（Windows↔Kali）联合验证本周未跑 | 本轮为 Kali 单机真实实例 | Windows TUN 不可用；不影响 Kali 侧结论 |

## 四、UI 残留判定

- Router transcript 会保留跨实例历史（`.state/ui/router.json`），所以在面板里能看到旧的
  `mcpfull-node` 回合 —— **预期行为**（历史记录），不是脏数据；未改动。
- 设置页工作区列表里的 demo/gui-ws/ui-check/roots-check/verify-1130 都是真实历史记录，保留。
- 3099 旁路实例面板加载正常（`panel-after-restore.png`，1/1 节点为宿主 win-node）。
