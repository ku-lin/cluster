# CLUSTER-10 控制面 3 副本验收（2026-11-30）

## 实现

- 新增 `scripts/control-3replicas.ps1`（裸机部署脚本）：
  - 启 3 个 ControlNode：`ctl-a:18200`、`ctl-b:18201`、`ctl-c:18202`，两两 `--peers`；
  - 可选 `-WithAgent` 启一个注册到 3 副本的 Agent（本次 17500）；
  - 打印 listener 与每个副本的 `router/quorum`。
- 不需要改控制面代码：quorum 由 `len(peers)+1` 计算，3 副本时为 2。

## 实测

- 启动：3 副本均 `quorum=2`（`launcher-output.txt`）。
- 任务 1（未故障）：`t-7cb96e4d` → `node-3rep`，输出 `THREE-REPLICA-1`，done（`task1.txt`）。
- **kill ctl-b（18201，PID 37944）** 后：
  - 只剩 18200/18202 在听（`listeners-after-kill.txt`）；
  - 任务 2 `t-6b0ee18a` 仍可认领并 done，输出 `THREE-REPLICA-2`（`task2.txt`）；
  - 18200/18202 的 `/control/state` 都看到两个任务，`quorum=2`（`remaining-replicas-state.json`）；
  - 日志：`control-3rep-ctl-a.log`、`control-3rep-ctl-b.log`（kill 前）、`control-3rep-ctl-c.log`。

## 限制

- 裸机 localhost 3 副本；未做 k8s manifest（脚本是裸机部署路径）。
- 副本状态通过 anti-entropy（1s）收敛；kill 瞬间的窗口未做压测。
- 3 副本都在同一台 Windows 主机，未跨机部署。