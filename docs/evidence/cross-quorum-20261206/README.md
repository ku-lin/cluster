# 三副本跨机 quorum 真跑（Kali 2 + Windows 1，quorum=2）

## 结论先说

**三副本拆两台真机跑通，3/3 轮全部 7/7 断言通过。** 稳态 9/9 任务 `done`；kill 掉 Kali 上
一个副本（`xm-k2`）后，存活的两个副本（`xm-win` + `xm-k1`）**仍报 quorum=2**，新提交的 3/3 任务
仍然 `done`（两台机器的节点各自执行）。同步负例（Kali 目标路径不可写）整轮 `failed`，不是 `done`。

| 轮次 | 断言 | kill | 稳态 | kill 后新任务 | 存活副本 quorum |
|---|---|---|---|---|---|
| run1 | **7/7** | `killed=251700` | 9/9 done | 3/3 done | win=2, k1=2 |
| run2 | **7/7** | `killed=252461` | 9/9 done | 3/3 done | win=2, k1=2 |
| run3 | **7/7** | `killed=253000` | 9/9 done | 3/3 done | win=2, k1=2 |

复跑：
```powershell
powershell -ExecutionPolicy Bypass -File scripts\cross-quorum.ps1 -Sync -Up   # 三副本 + 两 Agent + UI 网关
python scripts\cross-quorum-test.py                                           # 7 条断言 + 落盘
# 每次跑完 xm-k2 已被 kill；再跑前需重新 -Up
```

## 拓扑

| 角色 | 地址 | 说明 |
|---|---|---|
| 副本 `xm-win` | `https://192.168.70.1:18502` | Windows；peers = k1,k2；UDP 指标 18510 |
| 副本 `xm-k1` | `https://192.168.70.145:18500` | Kali；peers = win,k2 |
| 副本 `xm-k2` | `https://192.168.70.145:18501` | Kali；peers = win,k1（**被 kill 的那个**） |
| Agent `xm-winnode` | `https://192.168.70.1:17600` | 注册到三副本；20 caps（含 `skill:winsys`） |
| Agent `xm-kalinode` | `https://192.168.70.145:17201` | 注册到三副本；20 caps（含 `skill:kalisys`） |
| UI 网关 | `http://127.0.0.1:18550` | 同步负例走它；token 在 `.state/ui-xq/token` |

三副本各自 `quorum = (peers+1)//2 + 1 = 2`。跨机投票走 LAN + mTLS（CA `.state/tls/ca.crt`），不需要 TUN。

## 时间（wall_ms，含 0.2s 轮询粒度）

| 轮次 | 稳态 9 个任务 | kill 后 3 个任务 |
|---|---|---|
| run1 | 416 / 642 / 842 / 624 / 860 / 417 / 632 / 838 / 437 | 3572 / 4003 / 3553 |
| run2 | 633 / 1078 / 430 / 644 / 1277 / 842 / 633 / 653 / 641 | 3533 / 3786 / 3378 |
| run3 | 422 / 856 / 625 / 636 / 1080 / 636 / 840 / 847 / 858 | 3748 / 3973 / 3757 |

稳态 0.4–1.3s（含 `kalisys`/`winsys` 的 20–190ms 执行本身）；**kill 副本后首批任务 ~3.4–4.0s**：
认领要过 quorum，第一次 CAS 赶上版本发散会对齐一次 peer，其中**已死副本的投票/拉取各吃满 1.5s 超时**，
所以多花约 3s。这是「副本掉线后首个任务」的已知代价，不是卡住——后续任务回到 0.4–0.9s。

## 事件日志（run3 控制面 `xm-win`）

```
{'task': 't-64cfc580', 'event': 'dispatched', 'node': 'xm-kalinode', 'cap': 'skill:kalisys@1.0.0', 'router': 'xm-win'}
{'task': 't-d89612a5', 'event': 'dispatched', 'node': 'xm-winnode',  'cap': 'skill:winsys@1.0.0',  'router': 'xm-win'}
{'task': 't-9e092e1a', 'event': 'dispatched', 'node': 'xm-kalinode', 'cap': 'skill:uppercase@1.0.0','router': 'xm-win'}
```
kill 后（另一副本 `xm-k1` 的日志）仍是正常 `dispatched`，没有 `dispatch-failed` 堆积：

```
[control:xm-k1] {'task': 't-9c268bc1', 'event': 'dispatched', 'node': 'xm-winnode', 'cap': 'skill:winsys@1.0.0', 'router': 'xm-k1'}
```

`kill_k2` 现场：`ssh kali fuser -k -9 18501/tcp` → `killed=<pid>`，随后 `ss -ltn` 不再有 18501。

## 同步负例（顺带验证「不可写 ≠ done」）

工作区根目录：Windows 用可写临时目录，Kali 指向 `/proc/xm-bad-<rand>`（任何人都建不了）。
结果（三轮一致，`bad_sync`）：

```json
{"last_status": "failed",
 "nodes": {"xm-kalinode": {"status": "unreachable",
                           "errors": ["PermissionError: 路径不在允许的工作区根目录内: /proc/xm-bad-…"]},
           "xm-winnode":  {"status": "ready"}},
 "error": "可用节点不足（1），无法比对；检查各节点 skill:ws 是否在线"}
```
即：目标不可写 → 该节点 `unreachable` → 整轮 `failed`。**不会报 done。**

## 这轮修掉的脚本问题（首次真跑才暴露）

1. `cross-quorum.ps1` 原来**没起 UI 网关**，测试脚本的同步段必然 400/连接失败 → 补 `-UiPort` 与启动。
2. 副本状态探测用内联 `python -c`（引号嵌套）→ 永远 `UNREACHABLE`；改为 `python -m cluster status`。
3. Agent 没带 `examples/plugins-extra/{kali,win}` → `skill:kalisys`/`winsys` 不存在，节点专属用例
   全部 60s 超时；补 `--plugins`。
4. PowerShell 把脚本经管道喂给远端 `bash -s` 时会自动补 `\r`，`2>&1\r` 触发
   `ambiguous redirect`，Kali 的 k2/agent 起不来 → 远端改成 `tr -d '\r' | bash -s`。
5. 同步负例的工作区名固定 `xm-bad`，第二次跑报 400「已存在」→ 改成带随机后缀。

## 文件

- `quorum-run{1,2,3}.json`：每轮完整观测（replicas / steady / kill_k2 / after_kill_replicas / after_kill /
  bad_sync / 7 条 checks / ok）
- 脚本：`scripts/cross-quorum.ps1`（起停/同步/状态）、`scripts/cross-quorum-test.py`（7 条断言 + 落盘）