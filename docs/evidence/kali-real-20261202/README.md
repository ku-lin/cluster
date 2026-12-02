# Kali 真实实例验证（2026-12-02，Kali VM 内实际运行）

> 上一轮（2026-11-30 夜）因机器 5:00 关机中断；本轮重启 Kali VM 后重新部署并完整跑通，
> 并借此发现并修掉 3 个真实缺口（见「本轮修掉的缺口」）。

## 环境（真实 Kali，不是本机回放）

| 项 | 值 |
|---|---|
| OS | Kali 7.2.15+kali-amd64 (2026-11-03)，x86_64 |
| Python | 3.13.12 |
| 网络 | eth0 192.168.70.145/24；**TUN 未恢复，无 10.14.14.2**（见 known issue） |
| Docker | 守护进程可达（29.7.1），但本轮**未使用**，全部走非 Docker 路径 |
| 实例端口 | 控制面 19100（UDP 指标 19110）/ Agent 19101、19102、19103 / UI 网关 19150（仅回环） |
| 状态目录 | `~/cluster-test/kali-real-ui`（独立）、工作区根 `~/cluster-test/workspaces-kali` |
| 代码 | 与仓库 HEAD 同步（`cluster/*.py` 21 个文件编译通过） |

`environment.txt` 为原始采集。

## 关键路径结果

| 路径 | 结果 | 证据键 |
|---|---|---|
| 节点启动/注册 | 3/3 节点 alive（kali-a 14 caps、kali-b 14 caps、kali-selftest 17 caps） | `control_initial` |
| 网关鉴权 | 无 token → **401**；带 token → 200，3 节点 45 能力 | `gateway_no_token` / `gateway_with_token` |
| 任务分发执行 | `t-754cd735` → kali-a，`KALI-REAL-E2E`，19.25ms | `task_uppercase` |
| 工作区首轮同步 | done，3 文件复制到 kali-b/kali-selftest | `workspace_first_sync` |
| 冲突（defer） | partial，1 冲突（kali-a/kali-b 双 sha256），`keep=kali-a` 后 done，两端内容一致 | `conflict_pending` / `conflict_resolved` / `conflict_contents` |
| 离线恢复 | kill kali-b → run partial（kali-b unreachable），恢复后 retry → 新 run done，parent_run 指旧 run | `offline_partial_run` / `retry_after_partial` |
| 并发 | 同节点 2 个 worker **不同 pid 7299 / 7302**，均 done | `concurrency_seen` / `concurrency_results` |
| 内存限额 | `worker_memory_limit: limit=128MB signal=MemoryError backend=rlimit` | `mem_limit_fixed` |
| CPU 限额 | `worker_cpu_limit: limit=3.00s observed>=limit signal=SIGXCPU backend=rlimit` | `cpu_limit_fixed` |
| Watchdog | 卡死任务 3s 内被 kill，`dispatch_log` 有 `watchdog-killed`；CPU 正常任务不误杀 | `watchdog_stuck` / `watchdog_dispatch_events` / `watchdog_control_task` |
| Linux worktree | HEAD 不变、已有分支不变、只新增 `task/<id>`、产物落 `.state/artifacts/<id>` | `worktree_before` / `worktree_after` / `worktree_artifact` |
| worktree 撞名 | 拒绝：`分支已存在，拒绝覆盖` | `worktree_collision` |
| MCP 全能力 | resources list/read、prompts list/get、sampling（**显式 mock host**）均 done；`op=write` 显式 failed | `mcp_*` |
| 指标通道 | `http=0` 且 5 秒不增长，`udp` 增长，节点 `channel_latency_ms` 0.2–0.3ms | `channels_t0` / `channels_t5` / `node_latency` |
| diag | `/control/dump` 34 条目；`selfcheck` 返回 0（9/9）；三节点 metrics 正常 | `diag_*` |

## 本轮修掉的缺口（真实、可复核）

1. **节点级不可达时 retry 被 400 拒绝**（partial 而非 failed 时）：
   `wssync.retry` 之前只对 `status=="failed"` 重跑；Kali 上 3 节点场景离线一个 → `partial` → 重试 400。
   已改为「有非 ready 节点（或指定节点非 ready）就带新清单重跑」，实测 200、新 run done。
2. **Linux rlimit 超限原因不点名限制值**：原来只剩 `MemoryError: ` / `worker_no_result: exit=-24`。
   已在 `l1_agent` 把 `SIGXCPU` / `MemoryError` 翻译成
   `worker_cpu_limit: limit=3.00s ... signal=SIGXCPU backend=rlimit` 与
   `worker_memory_limit: limit=128MB ... backend=rlimit`。
3. **启动脚本不传指标通道参数**：`node-win.ps1` / `node-kali.sh` 之前无法开启 UDP 指标。
   已加可选参数（`-MetricsUdpPort`/`-MetricsUdp`、`CONTROL_METRICS_UDP_PORT`/`AGENT_METRICS_UDP`），
   不传时行为与原来一致。两脚本语法检查通过（PowerShell Parser / `bash -n`）。

回归：`python -m unittest discover -s tests` → **46 OK**；`python -m cluster selfcheck` → **9/9**。

## 本轮已知问题（不修，记录）

- **MCP 偶发 `can't start new thread`**：Kali 上首次 `mcp:full/resources list` 失败 1 次，
  随后连续 3 次全部 done（`verify-2-mcp-concurrency.json` → `mcp_resources_list_retries`）。
  触发面小、不可稳定复现；记录为已知问题（可能为瞬时线程/资源压力）。
- **Kali TUN 未恢复**：重启后 `10.14.14.2` 不存在；用户要求不自动触发 UAC，
  本轮未跑 `l0-kali.sh`。所有验证走 192.168.70.145 / 127.0.0.1，不影响结论。
- 上一轮已记的 **40s pending**（3 副本 kill 1 后）仍见 `cluster-10/20261130T-real-18100/KNOWN-ISSUE.md`。

## 文件

- `environment.txt`：Kali 环境原始输出
- `verify-1-core.json`：节点/鉴权/工作区/冲突/任务/MCP/watchdog/worktree/离线/diag 首次全量
- `verify-2-mcp-concurrency.json`：MCP resources 复测 + CPU 双并发
- `verify-3-fixes.json`：修复后复验（限额 reason、并发 pid、partial→retry、通道对照）
- `service-logs.txt`：控制面/Agent 日志尾部