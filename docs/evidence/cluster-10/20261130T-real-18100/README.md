# CLUSTER-10 真 18100 三副本复验（2026-11-30）

## 拓扑

- `win-router` 18100（原主控制面，重启后加入 peers 18101/18102，带 `--metrics-udp-port 18110`）
- `ctl-b` 18101、`ctl-c` 18102，两两 peers；quorum=2。
- 原启动命令（重启前）：
  `python -u -m cluster control --node-id win-router --port 18100 --tls-dir .state\tls --cert-name win`

## 实测

- 启动后 18100 `quorum=2`，peers 18101/18102；win-node/kali-node 重新注册，2/2。
- 任务 1 `t-df542dfa` → kali-node，done（`task1-t-df542dfa.json`）。
- kill 18102（pid 69620）后：
  - 18100/18101 在听；任务 2 `t-18b6bf6f` 先短暂 pending，随后 done；
  - 任务 3 `t-84b244db` done（`task2/3` JSON）。
- 18100/18101 的 `/control/state` 都看到任务与 quorum=2（`state-*.json`）。
- 日志：`control-win.log`、`control-18100-repl-b.log`、`control-18100-repl-c.log`。

## 说明

- kill 后任务 2 有一次“先 pending 约 40s 再 done”的延迟（CAS/anti-entropy 重试），不是卡死；
  任务 3 立即 done。触发条件/实测/可能原因见 [`KNOWN-ISSUE.md`](KNOWN-ISSUE.md)，按要求本轮不修。
- 测试后 18100 恢复单副本（不带 peers），保留 `--metrics-udp-port 18110`；18101/18102 停止。
  3080、17100、18150 未动。