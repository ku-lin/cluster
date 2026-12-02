# Kali 真实实例 · 阶段二（2026-12-02 夜，VM 内实跑）

承接 `../kali-real-20261202/`（阶段一：节点/任务/同步/冲突/限额/watchdog/worktree/MCP/diag）。
阶段二补三副本容错、并发 worktree、dashboard mTLS、真实 mesh IP 访问、UDP 通道对照。

## 环境

- Kali 7.2.15+kali-amd64，Python 3.13.12，**TUN 已恢复：`tun0 10.14.14.2/24`**。
- 三副本控制面：`k2-a:19300` / `k2-b:19301` / `k2-c:19302`（两两 peers，quorum=2）。
- Agent：`k2-node-19311`、`k2-node-19312`（普通）、`k2-selftest:19313`（selftest 能力）。
- UI 网关：`127.0.0.1:19350`（独立状态目录 `~/cluster-test/kali2-ui`）。
- UDP 指标：`0.0.0.0:19310`。
- Docker 可用（29.7.1）但本轮未使用，全程非 Docker 路径。

原始采集：`environment.txt`、`service-logs.txt`。

## 结果

| 关键路径 | 结果 | 证据键 |
|---|---|---|
| 三副本健康 | 19300/19301/19302 均 `quorum=2`、peers=2、两节点 alive | `replicas` |
| 任务（故障前） | `t-905f211c` → done，`K2-BEFORE`，30.6ms | `task_before_kill` |
| **kill 一个副本** | 杀 19302（pid 11101）后，19300/19301 仍 `quorum=2`；新任务 `t-4a4f0d0d` **仍 done**（`K2-AFTER-KILL`，25.5ms） | `killed_replica_pid` / `replicas_after_kill` / `task_after_kill` |
| 并发 worktree | 同时两个任务 → 两个独立 worktree `t-18e591c9` / `t-f54a512f`，两个分支，均 done；`git worktree list` 三条 | `worktree_worktrees_during` / `worktree_tasks` |
| 仓库未被污染 | HEAD 前后均 `025abd5...`；`status` 空；已有 `feature-a`/`main` 未动，只新增 `task/*` | `worktree_before` / `worktree_after` |
| dashboard mTLS | 无客户端证书 → `TLSV13_ALERT_CERTIFICATE_REQUIRED`；带 kali 证书 → 200 HTML | `dashboard_no_cert` / `dashboard_with_cert` |
| **真实 mesh IP** | 用 `https://10.14.14.2:19300/control/state` 访问控制面成功（`k2-a`，quorum=2） | `mesh_ip_control` |
| UDP 指标通道 | `http=0` 不增长；`udp` 600→609（5s）；三节点 `channel_latency_ms` 0.2–0.3ms | `channels_t0` / `channels_t5` / `nodes_latency` |

## 说明

- 阶段二没有改代码；修出的问题都在阶段一（见 `../kali-real-20261202/RESIDUAL-AUDIT.md`）。
- 杀副本后未见阶段一/`cluster-10` 记录的 40s pending：本轮 `submit` 直接命中存活副本且节点已收敛，
  该延迟仍按 known issue 记录（不可稳定复现）。
- 面板截图 `panel-host.png` 取自旁路 3099（宿主 1 节点环境），与本阶段 Kali 三副本是两套实例。

## 复现

```bash
# Kali 内
cd ~/cluster-test/cluster-app
bash /tmp/k2up.sh          # 起 3 副本 + 2 agent + UI + UDP
python3 /home/kali/cluster-test/kali_phase2_test.py
```