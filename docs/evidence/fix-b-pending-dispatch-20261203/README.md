# 修复 B：kill 副本后任务 ~40s pending

## 现象（修复前）

`cluster-10/20261130T-real-18100/KNOWN-ISSUE.md`：3 副本 kill 1 后，提交的任务先 pending
约 40s 才 done；无数据丢失，但延迟不可接受。

## 复现与两个独立根因

在 Kali 三副本（19300/19301/19302，quorum=2）+ 2 Agent 上复现：

### 根因 1：分派只试一个 URL，然后退回 5s 队列，继续挑同一台死节点

`_resolve_node_url()` 只返回一个地址；分派失败后 `_release_claim` + 置 `queued`，
`dispatch_once` 对 queued 有 5s 节流；期间死节点的 stale metrics 仍在（TTL 12s）且打分低，
于是下一轮又挑中它 —— 每轮 = 探测超时 + 5s 分派超时 + 5s 节流，几轮就几十秒。

实测：注册一个 URL 不可达的 `ghost` 节点（有 uppercase 能力、指标空载）
→ 修复前任务 1 **pending 90s 未完成**，任务 2 耗 **22.7s**（`verify-b.json` 之前版本）。

### 根因 2：三副本对同一 claim 的投票对称互斥

每个副本都只给自己投票、拒绝别人的 op_id；三个副本同步轮询时形成循环互斥，
谁都拿不到 2 票 → 该任务一直 pending，且**没有任何 dispatch_log 事件**
（`_claim` 失败是静默 `continue`）。这就是「第一条任务特别容易卡住」的原因。

## 修法（`cluster/l2_control.py`）

| 改动 | 说明 |
|---|---|
| `_candidate_urls()` + `_bad_urls` | 返回全部候选地址，把最近失败过的排最后（20s TTL 内跳过）；命中过的地址优先 |
| `dispatch_once` 的节点循环 | 一次分派里**逐个换节点重试**（`pick_node(exclude=...)`），不再第一个失败就退回 5s 队列 |
| `_node_cooldown`（10s） | 分派失败的节点短期冷却，`pick_node` 优先跳过（全冷却时才回退） |
| `_claim()` | 首次 CAS 失败后先 `sync_from_peers()` 对齐版本再试一次（避免版本发散导致永远投不出票） |
| `_release_claim()` | 值已经是 None 就不再写，避免每次 release 把版本 +1 造成副本发散 |
| `_router_loop` 抖动 | 每轮加 20–180ms 随机抖动，打散三副本的同步节奏，避免 claim 投票对称僵持 |

> 没有放宽 quorum：仍是 2/3 票才提交，`test_quorum_claim_single_winner` 依旧单赢家。

## 验证（Kali 三副本 + ghost 死节点）

| 场景 | 修复前 | 修复后 |
|---|---|---|
| 第 1 个任务（三副本争抢） | pending 90s | **done 0.7s** |
| 第 2 个任务（分派到 ghost） | 22.7s | **done 0.7–1.0s**（一次 dispatch-failed 后立刻换节点） |
| 连续 3 轮 × 3 任务 | — | **9/9 done，全部 ≤1.0s**（`three-runs.txt`） |
| 事件 | 无事件（静默卡住） | 一次 `dispatch-failed`（含 `node`/`tried`），随即 `dispatched` |

结果文件：`verify-b.json`、`three-runs.txt`。

仓库回归：`46 tests OK`；`selfcheck 9/9`（含「3 副本并发认领唯一赢家」）。

## 说明

- 顺带把 `dispatch-failed` 事件补上了 `node` 和 `tried`（之前只有 reason），便于排查。
- 仍不做应用层语义检测；本修复只针对「分派/认领」路径的延迟。
