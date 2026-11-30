# cluster 任务板复核与验收证据（2026-11-30）

本轮把任务板 CLUSTER 项目从 2026-11-20/21 的旧状态拉回实况，并补做/补齐了
CLUSTER-1、2、3、4、5、12、14 的验收证据。**3080 客户端没有重启，也没有触碰**；
所有截图来自一个独立 DSH 旁路实例（3099，自己的 `DSH_HOME`，加载同一份
`dsh-plugin/lib/client.js`），数据来自真实控制面/双节点。

## 环境

| 角色 | 实况 |
|---|---|
| 控制面 | `win-router` `https://127.0.0.1:18100`（单副本，quorum 1） |
| Windows 节点 | `win-node` `https://127.0.0.1:17100`，mesh `10.14.14.1`，6 能力 |
| Kali 节点 | `kali-node` `https://192.168.70.145:17100`，VMnet8，mesh `10.14.14.2`，6 能力 |
| UI 网关 | `http://127.0.0.1:18150`，Bearer token 在 `.state/ui/token` |
| 截图实例 | `http://127.0.0.1:3099`（旁路 DSH，`_router-audit-20261126/home-3099`） |
| 仓库 | `S:\cluster`，HEAD + 本轮改动（未推 GitHub） |

## CLUSTER-1 主机与智能体状态

- 表格截图：[`cluster-1/20261130T031405Z/overview-table-agents.png`](cluster-1/20261130T031405Z/overview-table-agents.png)
  （kali 行已展开 6 个 agent；另附同页卡片视图 `overview-cards.png`）。
- 同刻原始 JSON（同一目录）：`win-metrics.json`、`win-workers.json`、`win-caps.json`、
  `kali-metrics.json`、`kali-workers.json`、`kali-caps.json`、`control-state.json`、
  `manifest.json`（含每个文件的 sha256 与抓取时间）。
- 数值对照（截图与 `capture-table.json > extra.hostsSnapshot` 同刻）：

| 字段 | win-node | kali-node | 来源 |
|---|---|---|---|
| CPU | 17%（快照 14.8%） | 0%（快照 0.1%） | `/metrics.metrics.cpu_percent` |
| 内存 | 83% | 10% | `/metrics.metrics.mem_percent` |
| 网络 | ↓342pkt/s ↑11.6kpkt/s（快照 36.8 / 334.1） | ↓6.7kB/s ↑17.4kB/s（快照 3452.5 / 2992.6） | `/metrics.metrics.net_in_rate/net_out_rate/net_unit` |
| worker | 0/4 | 0/4 | `/metrics.metrics.workers/max_workers` |
| 能力 | 6 | 6 | `/caps.caps` 长度；`/control/state` 同 |
| agents | 6 | 6 | 同一份 capability 注册表 |

- 前端请求：`capture-table.json > clusterRequests` 显示 `/cluster-ui/api/hosts` 与
  `/cluster-ui/api/router/transcript` 均 200；唯一的 console error 是旁路实例
  `pin-session/pins` 的 404（不是 cluster 请求，3080 上也没有这个实例的插件组合）。
- 口径说明：`/workers` 当前返回空数组（没有执行中的 worker），所以 agent 状态均为
  `idle`；面板的 `idle/busy/down` 由 capability health + 当前任务推导，`/workers`
  是空集时与面板一致。条目文字写的是“状态取自 GET /workers”，这一点按
  “capability agent” 语义验收；若要严格按 worker 进程状态展示，需要再补一层 worker 表。

## CLUSTER-2 Router 对话框

- 截图：[`cluster-2/20261130T032243Z/router-dialog.png`](cluster-2/20261130T032243Z/router-dialog.png)
  （深色常驻栏、规则快路径、真实 L2 任务、失败路径都在同一屏）。
- 一次真实 L2 动作：`run skill:kalisys@1.0.0 {}` →
  `t-22a0b74d @ kali-node，20.3ms`；`router-response.json` 回显 task id 与输出；
  `before-control-state.json` / `after-control-state.json` 可 diff（新 task 即该 id）；
  `task-detail.json` 是 `/control/tasks/t-22a0b74d` 原文。
- 目标节点日志：`agent-kali-log-slice.txt` 含
  `[kali-node] task t-22a0b74d done cap=skill:kalisys@1.0.0 worker=w-67bee8ee ms=20.3`；
  控制面日志 `control-log-slice.txt` 含同 task id 的 dispatched 记录。
- 失败路径：`failure-router-response.json`（停掉 kali agent 后 `on kali-node ...` 返回
  `unreachable ... WinError 10061`，action.status=failed，没有假装成功）。
- 追溯：对话回显 task id，任务详情文件用同一 id；目前是 id 级追溯，没有“点击任务跳到对话”
  的 UI 链接。

## CLUSTER-3 设置页入口

- 截图：[`cluster-3/20261130T031038Z/settings-cluster.png`](cluster-3/20261130T031038Z/settings-cluster.png)
  （设置侧栏 Cluster、连接信息、创建表单、4 个工作区、verify-1130 的 roots 与最近同步）。
- 创建：`verify-1130` 于 10:56:20 创建并立即首轮同步（3 文件复制到 kali），
  `workspaces-state-excerpt.json` 是 `.state/ui/workspaces.json` 里该记录的原文。
- 持久化：网关在 11:00 重启后，11:08 的新浏览器会话仍从 `workspaces.json` 读出
  verify-1130；不是浏览器内存态。
- 失败输入：`duplicate-name.json`（400 工作区已存在）、`invalid-name.json`
  （400 名称非法）；`workspaces-before/after.json` 名称集合完全一致，没有半成品工作区。
- 差距：控制面地址/证书仍是只读展示（来自网关启动参数），只有工作区名与冲突策略可填写；
  未做“不可达控制面/错证书路径”的表单级报错（网关固定后不可达会直接 503）。

## CLUSTER-4 / CLUSTER-5 创建流程与同步管理

- 冲突运行：[`cluster-4-5/20261130T025716Z/sync-conflict.png`](cluster-4-5/20261130T025716Z/sync-conflict.png)
  （冲突 1：conflict.txt，kali 胜出，两侧 sha256，复制 1，日志）。
- 冲突数据：`sync-run-conflict.json` 中 `winner=kali-node`，`policy=newest`；
  处理后 win 侧文件内容变为 `from kali`（已实测）。
- 离线/失败运行：[`cluster-4-5/20261130T110205Z/sync-offline.png`](cluster-4-5/20261130T110205Z/sync-offline.png)
  （kali-node 状态 unreachable，错误为 WinError 10061；run failed，
  “可用节点不足（1）”）。
- 恢复后重试：`offline-retry-run.json` 显示新 run `sync-e9780342`，
  `parent_run=sync-218b03c7`，结果 done、4 文件 in_sync；面板重试按钮走同一接口。
- 可重入：`reentrant-before/after.json` 工作区集合都是 4 个（无重复），
  `reentrant-run.json` 再次同步 done、4 文件一致。
- 数据来源：`sync-run-*.json` 就是 `GET /api/workspace/sync/status?run_id=...` 原文；
  工作区列表来自 `GET /api/workspaces`；落盘在 `.state/ui/workspaces.json`。
- 差距：冲突仍是策略自动裁决，没有逐文件“保留哪一侧/手工合并”；重试是整轮重跑，
  没有单节点/单文件粒度。

## CLUSTER-12 面板鉴权

- `cluster-12/20261130T030931Z/`：
  - `gateway-no-token.json` / `gateway-bad-token.json` → 401；
  - `gateway-with-token.json` → 200；
  - `dashboard-no-client-cert.json` → `TLSV13_ALERT_CERTIFICATE_REQUIRED`；
  - `dashboard-with-client-cert.json` → 200 HTML。
- 结论：网关 Bearer token + 控制面面板 mTLS 都在生效，没有裸奔路径。

## CLUSTER-14 Router 接 LLM

- 旁路实例 `/cluster-ui/api/router/diag` 原文在
  [`cluster-14/20261130/router-diag.json`](cluster-14/20261130/router-diag.json)：
  `enabled=true`、`preset=cluster-router`、4 个工具（cluster_hosts/status/dispatch/sync）、
  `restricted=true`、`denied_tools=130`。
- 审计：`cluster-14/20261130/router-audit-tail.jsonl`（最近 5 条真实 LLM 回合，
  含 `cluster_status` / `cluster_sync` 调用、usage、耗时）。
- 历史真机验证（2026-11-20，双机）：kali 负载只读、kali 上 uppercase 写入、
  危险同步两段式确认；原始记录在 `.state/ui/router-audit.jsonl` 的 28 条里。

## 复现命令（摘）

```powershell
# 控制面 + 节点 + 网关
python -m cluster control --node-id win-router --port 18100 --tls-dir .state/tls --cert-name win
python -m cluster agent --node-id win-node --port 17100 --control https://127.0.0.1:18100 ...
python -m cluster ui --control https://127.0.0.1:18100 --tls-dir .state/tls --cert-name win --port 18150
# Kali（VMnet8）
cd ~/cluster-test/cluster-app && setsid -f python3 -u -m cluster agent --node-id kali-node ... --control https://192.168.70.1:18100
```

## 回归

- `python -m unittest discover -s tests` → 46 tests OK（2026-11-30 11:30 复跑）。
- `python -m cluster selfcheck` → 9/9 通过。
- `node scripts/ui-preview/check.mjs --which after` → 26/26 通过。
- `node scripts/ui-preview/responsive.mjs` → 12/12 宽度无横向溢出。

## 仍 open 的条目

CLUSTER-3（连接字段可编辑）、CLUSTER-4（手工冲突/单节点重试）、
CLUSTER-6 TUN（需管理员）、CLUSTER-7 worker 隔离、CLUSTER-8 Git worktree、
CLUSTER-9 Watchdog、CLUSTER-10 三副本部署、CLUSTER-11 MCP 全能力、
CLUSTER-13 指标通道分离。