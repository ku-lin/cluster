> **2026-12-03 已修复**：根因与验证见 [`../../fix-b-pending-dispatch-20261203/README.md`](../../fix-b-pending-dispatch-20261203/README.md)

# Known issue：真 18100 三副本 kill 1 后一次 40s pending（不修）

## 触发条件

- 3 副本 18100/18101/18102，quorum=2；
- kill 18102 后，同时向 18100 提交任务；
- 两个存活副本都在跑 `dispatch_once`，都可能先抢到 claim。

## 实测

- 任务 `t-18b6bf6f`：kill 后先 `pending` 约 **40s**，随后 done（kali-node）；
- 紧接着的 `t-84b244db` 立即 done；
- 无数据丢失、无重复执行；任务最终结果正确。
- 时间线：`t-18b6bf6f` created 1796025920.49，updated 1796026211.08（约 290s 包含等待/重试；
  其中可观察 pending 约 40s 后完成；以日志为准）。

## 可能原因

- 两个存活副本同时 `_claim`：CAS 投票互斥，一个赢家；
- 赢家本地 `pick_node` 若在 anti-entropy 收敛前还没拿到节点/指标，会 release + 置 `queued`；
- `dispatch_once` 对 `queued` 有 5s 重试节流，另一副本随后再抢；多轮后收敛。
- 不是 CAS 假成功，也不是任务丢失。

## 处置

按 Router 要求：**本轮不修**，避免为边缘延迟改副本逻辑。若后续要修，方向是
“claim 前先确认本地有可用节点”或“queued 任务由有节点的副本优先抢”，需要单独设计/压测。