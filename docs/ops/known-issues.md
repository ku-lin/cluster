# Cluster 运维与已知问题（2026-12-03）

给后来人看的**结论 + 阈值**，不必重读 `docs/evidence/` 里的证据目录。
每条都标了「症状 → 根因 → 阈值/开关 → 怎么确认」。

**从零起停、跑验收、确认停干净**：见 [跨机集群操作手册](cross-machine-runbook.md)（含逐步命令与期望输出）。

## 1. worker 内存预算（MCP 偶发 `can't start new thread`）

- **症状**：任务 failed，错误是 `MCP server <name>: 线程创建失败（can't start new thread）`，
  或 `worker_memory_limit: ... signal=MemoryError`；只在小预算节点上稳定出现。
- **根因**：worker 进程的 `RLIMIT_AS` 限制的是**虚拟内存**。CPython 线程默认栈 8MB，
  glibc 还会给每个线程建 64MB malloc arena；起 MCP 子进程时 fork/exec 让 VmPeak 翻倍
  （实测单进程 **VmPeak 102MB**，常驻只有 ~37MB）。
- **阈值（实测，Kali）**：
  - 开了 `MALLOC_ARENA_MAX=2` + 512KB 线程栈后：**96MB 可用，64MB 不可用** → 代码把下限定为 **128MB**。
  - `--worker-mem-mb` 低于 128 会被**钳制到 128 并打 warning**（不会静默接受）。
- **已内置**：worker 启动即 `threading.stack_size(512*1024)`，子进程环境 `MALLOC_ARENA_MAX=2`。
- **怎么确认**：agent 日志出现 `warning: --worker-mem-mb=32 低于实测下限（128MB）`；
  任务结果 `limits.thread_stack_kb == 512`。

## 2. Watchdog（行为级看门狗）

- **症状（旧）**：合法但长时间 sleep/等 I/O 的任务在阈值后被误杀为 failed。
- **根因**：旧判据只有「CPU 无进展」。
- **现在的判据**：worker 每 **0.5s** 写心跳文件 `<result>.hb`；watchdog 每秒采样，
  **CPU 前进 ≥0.02s 或 心跳 mtime 前进** 都算进展；两者都停超过 `--watchdog-stuck-s` 才杀。
- **阈值/开关**：
  - `--watchdog-stuck-s`：默认 **30s**（测试用 3s）。
  - `--watchdog-max-s`：单任务 wall 上限，**默认 0（关闭）**；触发时 reason 为 `watchdog_runaway`。
  - reason 形如：`watchdog_stuck: no_progress=3.0s limit=3.0s pid=... pids=[...] heartbeat_age=4.9`。
- **仍然检测不到**：语义层面的「跑偏」（输出不对）；只有冻结/挂起 + wall 超限。
- **怎么确认**：`/control/state` 的 `dispatch_log` 有 `watchdog-killed` 事件（带 task/worker/node/reason）。

## 3. 分派与认领（kill 副本后长 pending）

- **症状（旧）**：3 副本 kill 1 后，任务 pending 几十秒才 done；有时完全静默（无事件）。
- **根因（两个）**：
  1. 分派只试一个地址，失败就退回 `queued` 并吃 5s 节流；死节点的 stale metrics 还在（TTL 12s）且打分低，
     下一轮又被选中 → 每轮 = 探测超时 + 5s 分派超时 + 5s 节流。
  2. 三副本对同一 claim 的投票**对称互斥**（各自只给自己投票、拒绝别人 op_id），拿不到 2 票 → 静默卡住。
- **阈值/开关**：
  - 坏地址 TTL **20s**（`_bad_url_ttl`）；节点冷却 **10s**（`_node_cooldown_s`）。
  - 同一轮分派内**逐个换节点重试**（`pick_node(exclude=...)`），不再退回 5s 队列。
  - `_claim` 失败先 `sync_from_peers()` 对齐版本再试一次；`_release_claim` 值已空则不重复写（避免版本发散）。
  - 路由轮询加 **20–180ms** 随机抖动，打散三副本同步节奏。
  - quorum 规则未动：仍是 2/3 票，单赢家测试仍通过。
- **事件字段**：`dispatch-failed` 现在带 `node`（哪个节点）、`tried`（试过的地址列表）、`nodes_tried`（本轮试了几个节点）、`elapsed_ms`（这次尝试耗时）。
- **怎么确认**：`/control/state → dispatch_log` 里看到一次 `dispatch-failed` 后紧跟 `dispatched` 到另一节点。

## 3.1 执行节点掉线 → 任务回收重派（跨机）

- **症状（旧）**：任务派到某节点后该节点掉线，任务永久 `running`，没有任何事件。
- **现在的行为**：`dispatch_once()` 每轮先跑 `_reap_stale_running()`。**同时**满足两条才回收：
  ① 承载任务的节点不在 alive 节点表；② 任务 `age > task_stale_s`（默认 **10s**）。
  回收 = 释放 claim → `pending`、`attempts+1`、落 `requeued` 事件（带 `node` / `age_s`），随后正常重派。
- **接管时延** = `max(node_ttl, task_stale_s)` + 一个分派轮询（0.3s）。实测（Kali 心跳 1s / TTL 4s）：
  kill 后 **7.92–8.01s**，dispatch 后 **10.17–10.28s**（3/3 轮一致）。
- **阈值**：`--node-ttl`（Agent，默认 **15s**）决定「多久判死」；`task_stale_s`（控制面，10s）防误抢。
  **不变量：`node_ttl ≥ 2 × heartbeat_interval`**（代码已钳制）。TTL 短于心跳会让节点在 alive/dead
  之间闪烁——实测过：心跳 5s + TTL 3s，12s 采样正好判死，**活节点的任务被误回收、重复执行**。
  快速接管用「`--heartbeat-interval 1 --node-ttl 4`」；生产默认 5s/15s。
- **活节点慢任务不会被抢**（负控 3/3）：节点 alive 时无论任务跑多久都不回收。
- **怎么确认**：`/control/state → dispatch_log` 出现 `{"event":"requeued","node":...,"reason":"node not alive","age_s":...}`，
  任务记录 `attempts` +1；证据见 `docs/evidence/cross-node-recovery-20261206/`。

## 3.2 控制面副本掉线 → quorum 仍成立（三副本拆两机）

- **结论**：3 副本（Kali 2 + Windows 1，quorum=2）kill 掉一台上的一个副本后，**存活两副本仍报
  quorum=2，新任务仍能 done**（3/3 轮，17 个任务全 done）。证据 `docs/evidence/cross-quorum-20261206/`。
- **代价（已知）**：副本刚死时**首个任务多花 ~3s**（实测 3.4–4.0s，稳态 0.4–1.3s）。原因是认领要过
  quorum，第一次 CAS 若撞上版本发散会 `sync_from_peers()`，对已死副本的投票/拉取各吃满 1.5s 超时。
  后续任务恢复正常；不是卡住，也不需要人工干预。
- **阈值相关**：`CLAIM_TTL`、peer 请求超时 1.5s、`sync_from_peers` 逐 peer 1.5s；副本数越多，单次
  对齐开销越大。三副本是当前验证过的配置上限。
- **怎么确认**：`/control/state → router.quorum` 仍为 2；`nodes` 两个 Agent 都 alive；`dispatch_log`
  没有连续 `dispatch-failed`。`scripts/cross-quorum-test.py` 的 7 条断言覆盖这条。

## 4. 指标通道（UDP）

- 控制面 `--metrics-udp-port <port>`；Agent `--metrics-udp host:port` 后**只发 UDP**，不再 POST `/control/metrics`。
- `/control/state → metrics_channels`：`http` 是历史累计（切 UDP 后不再增长），`udp` 持续增长；
  节点 `metrics.channel_latency_ms` 正常应 < 5ms（本机/局域网实测 0.2–0.6ms）。
- 脚本已支持：`node-win.ps1 -MetricsUdpPort 18110 -MetricsUdp 127.0.0.1:18110`；
  `node-kali.sh` 用 `CONTROL_METRICS_UDP_PORT` / `AGENT_METRICS_UDP`。

## 5. 一键起停

```powershell
powershell -ExecutionPolicy Bypass -File scripts\cluster-up.ps1      # 控制面+Agent+UI+UDP 自检
powershell -ExecutionPolicy Bypass -File scripts\cluster-up.ps1 -Port 18100 -UiPort 18150 -MetricsUdpPort 18110
```
单副本 quorum=1；要接对端副本用 `node-win.ps1 -PeerControl https://<peer>:18101`。
**开机自启尚未注册**（需用户决定是否装服务/计划任务）。

## 6. 尚未解决的已知项

| 项 | 状态 | 说明 |
|---|---|---|
| `-11` MCP sampling | 显式 **mock host**（`cluster-mock-sampling:`） | 协议往返真实，但不接真实模型；不要当实靶 |
| Windows TUN | 当前不可用（`easytier-core` 不在、无 10.14.14.1） | 需一次 UAC，需用户操作；Kali TUN 可用 |
| 开机自启 | 未注册 | 目前靠 `cluster-up.ps1` 手工一条命令恢复 |
| 跨机验证 | ✅ 已做（LAN HTTP，不用 TUN） | 见 `docs/evidence/crossmachine-20261203/` |
| 跨机掉线回收 | ✅ 已验证（kill 后 ~8s 重派） | 见 `docs/evidence/cross-node-recovery-20261206/` |
| 三副本跨机 quorum | ✅ 已验证（kill 1 副本后仍 quorum=2） | 见 `docs/evidence/cross-quorum-20261206/` |
| 40s pending | ✅ 已修复 | 见上文第 3 节 |
| MCP 线程失败 | ✅ 已修复 | 见上文第 1 节 |
| watchdog 误杀长 sleep | ✅ 已修复 | 见上文第 2 节 |

## 7. 回归

`python -m unittest discover -s tests` → **62 tests**（含 `tests/test_regressions.py` 的 16 条：
心跳看门狗 4、分派冷却/重试 3、掉线回收 2、node-ttl 3、worker 预算 4）；`python -m cluster selfcheck` → 9/9。

### 自检/断言要按名字取对象，不要取「第一个」

`selfcheck.check_adapters()` 原来写的是 `next(a for a in adapters if a.kind == "skill")`，然后断言它
返回 `upper` 字段——**新增一个 skill 插件（`examples/plugins/skills/sleep`）后它就会拿到 sleep，
整条 L4 自检直接 8/9 失败**，而代码其实没问题。这类「取第一个再断言具体行为」的写法，每次新增插件/
节点/能力都会随机打断自检。改法：按 `name == "uppercase"` 精确定位，或断言「所有该 kind 的适配器都
满足接口」，不要依赖加载顺序。

同理适用于：断言任务落到「某个」节点、拿 `nodes[0]` 当主角、`caps[0]` 当默认能力。写死名字或按条件筛选。
