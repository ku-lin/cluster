# cluster 第二批验收证据（2026-11-30 13:3x）

本批按 Router 指定顺序完成 **CLUSTER-3 → CLUSTER-4**；环境未关，3080 未重启。
截图仍来自旁路 DSH 3099（独立 `DSH_HOME`），数据来自真实控制面与 win/kali 双节点。

## CLUSTER-3 设置页入口

- 截图：[`cluster-3/20261130T054244Z/settings-connection.png`](cluster-3/20261130T054244Z/settings-connection.png)
  （连接信息三字段可编辑：控制面 URL / TLS 目录 / 证书名；下方新建工作区有 win/kali 根目录输入）。
- 连接 API：
  - `connection-test-valid.json` → 200，rtt 18ms；
  - `connection-test-bad-url.json` → 400（不是 http/https 完整 URL）；
  - `connection-test-missing-cert.json` → 400（ca/crt/key 缺失路径）；
  - `connection-test-unreachable.json` → 400（WinError 10061）；
  - `connection-save.json` → 200；`connection.json` 是落盘原文；
  - `connection-view-after-restart.json` → 网关重启后 `saved=true`、saved_at 保留，`/api/hosts` 仍 2/2。
- 工作目录可配置：`roots-check.json` + `roots-check-run.json` + `roots-tree-win.txt` /
  `roots-tree-kali.txt`，自定义根两端各 3 个文件一致。
- 失败输入不产生半成品：`workspaces.json` 在失败测试前后名称集合不变（3 个工作区）。

## CLUSTER-4 创建流程 / 冲突与重试

- 截图：[`cluster-4/20261130T054431Z/sync-partial.png`](cluster-4/20261130T054431Z/sync-partial.png)
  （run partial：2 个冲突待处理 + blocked4 写失败；每个冲突有「保留 kali-node / 保留 win-node /
  标记手工合并」，逐节点表有「重试该节点」）。
- 待处理冲突：`run-pending-conflicts.json`（`sync-aef526ef`，conflicts=2，failed=1，
  status=partial，error 明确“有 2 个冲突待处理”）。
- 人工保留一侧：`run-resolved-keep-win.json`（`sync-4708c34d`，defer 后两侧原样；
  `keep=win-node` → status done，copied 1，conflict.resolution=`keep:win-node`）。
  内容对照 `contents.txt`：win/kali `manual.txt` 都是 `win-version`。
- 标记手工合并：`run-manual-mark.json`（`sync-421927fe`，`keep=manual` → resolved=true，
  不覆盖；`contents.txt` 里 manual2 两侧仍不同）。
- 单节点重试：`run-node-retry-before.json`（`sync-3ba6ce56`，partial，2 个
  `write@kali-node` 失败）→ 删掉 kali 上的目录 → `run-node-retry-after.json`
  （同一 run，attempt=2，done，failed=0，kali written=2）。
- 可重入：新建/重跑不产生重复工作区；`run-ids.json` 记录四个 run id。

## 回归

- `python -m unittest discover -s tests` → 46 OK。
- `python -m cluster selfcheck` → 9/9。
- `node scripts/ui-preview/check.mjs --which after` → 26/26。
- `node scripts/ui-preview/responsive.mjs` → 12/12。

## 仍未做（后续批次）

CLUSTER-6 TUN（需管理员）、7 worker 隔离、8 Git worktree、9 Watchdog、10 三副本部署、
11 MCP 全能力、13 指标通道分离。