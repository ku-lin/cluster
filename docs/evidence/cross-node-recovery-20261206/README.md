# 跨机执行节点「真掉线」→ 任务回收重派（2026-12-06）

## 结论先说

两机真拓扑下，**杀掉正在执行任务的节点**，任务在 **8.0s（7.92–8.01s，3/3 轮）** 内被回收到可重派，
`attempts` 1→2，`dispatch_log` 出现 `requeued`（`age_s≈10.2`），随后由**另一台机器**的节点接手跑完，
输出与原任务一致。**负控 3/3 轮**：活节点上的 22s 长任务在 12s 检查点仍是 `running`，未被抢、无 `requeued`。

| 用例 | 期望 | 实测（3 轮一致） |
|---|---|---|
| kill 执行节点 → 回收 | ≤10s 内不再是永久 running | **7.92 / 7.92 / 8.01s**（从 kill 起算） |
| 回收判据 | attempts+1、requeued 事件 | attempts **2**；事件 `age_s=10.2~10.3` |
| 接手完成 | 另一台机器 done | **rec-winnode done**，`echo=positive-node-loss` 一致 |
| 负控：活节点慢任务 | 不得被回收 | 12s 时 `running`，attempts 未增长，0 条 requeued |
| 单轮断言 | — | **17/17 PASS**（`recovery-run{1,2,3}.json → checks`） |

复跑（三次独立运行）：
```powershell
powershell -ExecutionPolicy Bypass -File scripts\cross-node-recovery.ps1 -Sync -Up
python scripts\cross-node-recovery.py      # 自带拓扑复位；17 条断言 + 落盘 recovery.json
```
`scripts/cross-node-recovery.py` 每轮开始会自己调 `-Up` 复位拓扑（上一轮验收会把 Kali Agent 杀掉），
所以单独重跑它即可。

## 拓扑（全部 LAN + mTLS，不需要 TUN）

| 角色 | 地址 | 说明 |
|---|---|---|
| 控制面 `rec-win` | `https://192.168.70.1:18100`（Windows） | 单副本 quorum=1，UDP 指标 18110；本验收的**唯一控制面** |
| `rec-kalinode` | `https://192.168.70.145:17200`（Kali VM） | 心跳 **1s** / node-ttl **4s**；`--control https://192.168.70.1:18100` |
| `rec-winnode` | `https://192.168.70.1:17100`（Windows） | 默认心跳 5s / TTL 15s；**正例前才启动**，作为接手方 |

注册方式：Agent 主动 `POST /control/nodes` 到控制面，mTLS 双向认证（CA `.state/tls/ca.crt`，
Windows 用 `win.*`、Kali 用 `kali.*`；证书 SAN 已含 `192.168.70.1` / `192.168.70.145`）。
控制面按注册里的 `ttl` 判活：`expiry = now + ttl`，Agent 每次心跳重注册刷新。

为什么负控要「先只留 Kali 一个节点」：保证长任务一定落在 Kali；正例开始前再拉 Windows Agent，
这样「接手方」出现的时间点可控，不会让任务一开始就落到 Windows 上。

## 前后 state（run3）

kill 前（两节点都 alive，任务在 Kali 上跑）：
```json
{"nodes": {"rec-kalinode": true, "rec-winnode": true},
 "task": {"id": "t-742cfa8e", "status": "running", "node_id": "rec-kalinode",
          "worker_id": "w-cea79091", "cap_id": "skill:sleep@1.0.0"}}
```
kill Kali Agent 后（`fuser -k -9 17200/tcp`，返回 `2005600` = 杀掉的 pid）：
```json
{"nodes": {"rec-winnode": true}}
{"t-b7817621": {"status": "done", "node": "rec-kalinode"},
 "t-742cfa8e": {"status": "done", "node": "rec-winnode", "attempts": 2}}
```

## 事件日志（run3，`/control/state → dispatch_log`）

```
{"task": "t-742cfa8e", "event": "dispatched", "node": "rec-kalinode", "worker": "w-cea79091", "cap": "skill:sleep@1.0.0"}
{"task": "t-742cfa8e", "event": "requeued",   "node": "rec-kalinode", "reason": "node not alive", "age_s": 10.2}
{"task": "t-742cfa8e", "event": "dispatched", "node": "rec-winnode",  "worker": "w-0fd3dd7f", "cap": "skill:sleep@1.0.0"}
```
控制面日志同样的三条（`.state/logs/rec-control.log`，摘录见 `control-log.txt`）。
接手执行的是**原任务**：返回 `{"slept": 25.0, "host": "DESKTOP-PD3AE9A", "echo": "positive-node-loss"}`。

## 耗时分布（3 轮独立运行）

| 轮次 | kill→requeued | dispatch→requeued | 事件 age_s | 最终节点 |
|---|---|---|---|---|
| run1 | 8.01s | 10.28s | 10.3 | rec-winnode |
| run2 | 7.92s | 10.17s | 10.2 | rec-winnode |
| run3 | 8.00s | 10.25s | 10.2 | rec-winnode |

kill→requeued 稳定在 8s 左右，因为回收时刻由 **`task_stale_s=10s`** 决定（任务从 dispatch 起算的
age 到 10s），而 kill 发生在 dispatch 后约 2s。所以「从 kill 起算」的快慢取决于**你多早杀**，
「从 dispatch 起算」才是阈值本身的体现（10.2–10.3s，与 `task_stale_s` 吻合）。

## 10s 这个阈值的依据

回收需要**同时**满足两个条件：① 承载任务的节点不在 alive 节点表；② 任务 `age > task_stale_s`。

- **为什么不是 5s**：5s 和「节点重新注册/副本 anti-entropy 抖动」是同一量级。本轮第一次跑负控就撞到了
  这个问题——当时 `node-ttl=3s` 小于心跳 5s，节点在「在线/离线」之间闪烁，12s 采样那一刻正好被判死，
  **活节点的任务被回收（attempts 1→2）**。5s 的阈值会让这类瞬时失联更容易误伤，代价是**任务被重复执行**。
- **为什么不是 30s**：默认任务 `wall_s = timeout - 5`（常见 25s）。阈值 30s 意味着一个掉线任务可能
  把整个任务预算耗完才被回收，等于没有接管能力。
- **10s 的位置**：大于「心跳周期 ×2~3 + 分派轮询 0.3s + 副本 jitter 20–180ms」的抖动上界，
  小于默认任务 wall（25s）；实测接管时延 = `max(node_ttl, task_stale_s)` + 一个分派轮询 ≈ 8s（node_ttl=4s）。
- **配套不变量（本轮新增）**：`node_ttl ≥ 2 × heartbeat_interval`。TTL 短于心跳周期会让节点反复
  「死了又活」，是误回收的直接来源；代码里已钳制，CLI 也加了 `--heartbeat-interval` 让两者可一起调小。

## 本轮发现并修掉的问题

| 现象 | 根因 | 修法 |
|---|---|---|
| 负控失败：活节点 22s 任务在 12s 时被回收（attempts 1→2） | Kali Agent 心跳 5s，而 `--node-ttl` 设成 3s → 注册每 5s 才刷新一次、3s 就过期，节点在 alive/dead 间闪烁 | `Agent.node_ttl = max(3, node_ttl, heartbeat*2)` 钳制；新增 `--heartbeat-interval`；快速接管配置改为「心跳 1s + TTL 4s」 |

## 本轮没做的事（不要当成做了）

- **三副本跨机 quorum 变体**（`scripts/cross-quorum.ps1`：Windows 1 副本 + Kali 2 副本、quorum=2、
  kill 副本后存活两副本仍能提交）本轮**没有执行**——它属于另一条验收，需要 UI 网关和额外的端口放行。
  脚本已随本次提交入库，但状态是「未跑通验证」，不要引用为结论。
- Windows 侧 TUN / mesh 网段寻址仍未启用（本验收全程走 192.168.70.x underlay）。

## 文件

- `recovery-run{1,2,3}.json`：三轮完整观测（checks、前后 state、事件、耗时、kill 输出）
- `control-log.txt`：控制面日志摘录（dispatched → requeued → dispatched）
- 脚本：`scripts/cross-node-recovery.ps1`（拓扑起停/同步）、`scripts/cross-node-recovery.py`（验收）
- 能力：`examples/plugins/skills/sleep`（可控时长长任务，验收专用）