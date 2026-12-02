# 跨机验证：Windows 控制面 ↔ Kali 节点（LAN HTTP，不用 TUN）

## 结论先说

**任务分发与工作区同步不需要 TUN**：控制面在 Windows 18100，Kali agent 通过
`https://192.168.70.1:18100` 注册（LAN），控制面再按 `https://192.168.70.145:17200`
把任务下发回 Kali。全程只用 LAN HTTP + mTLS，**Windows 侧 TUN 关闭也跑通**。

必须 TUN 才有意义的只有 mesh 网段本身那几项，见最后一节。

## 拓扑（真机两节点）

| 角色 | 地址 | 说明 |
|---|---|---|
| 控制面 | `https://127.0.0.1:18100`（Windows） | 单副本 quorum=1，UDP 指标 18110 |
| win-node | `https://10.14.14.1:17100`（advertise） | Windows agent（TUN 关闭，mesh 地址实际不可达） |
| kali-node | `https://192.168.70.145:17200` | Kali agent，显式用 underlay 地址 advertise |

> win-node 仍按习惯 advertise mesh IP（10.14.14.1）。分派时该地址不可达 →
> 新加的「候选地址 + 坏地址降级」逻辑立刻回退到 underlay 成功，任务未受影响（本轮同时验证了 fix-b）。

## 结果

| 用例 | 期望 | 实测 |
|---|---|---|
| 节点注册 | 两节点 alive | 2/2，kali 14 caps / win 14 caps（`crossmachine.json → nodes`） |
| Kali 专属能力 `skill:kalisys` | 落 kali-node | **done，node=kali-node**，21.1ms，输出 `host=kali / Linux / 7.2.15+kali` |
| Windows 专属能力 `skill:winsys` | 落 win-node | **done，node=win-node**，146.9ms，输出 `host=DESKTOP-PD3AE9A / Windows / 11` |
| 通用能力 `skill:uppercase` | 任一节点 | done，node=kali-node，`CROSS MACHINE` |
| Kali 上 MCP `mcp:full/resources` | 远端 MCP 往返 | done，返回 `test://hello` |
| **跨机工作区同步** | Windows 播种 → 复制到 Kali | run `sync-72f270bd` **done**，`copied=3`，kali written=3 |

Kali 侧真实落盘（`kali-files.txt`）：

```
/home/kali/cluster-test/workspaces/xm-sync/README.md     269B
/home/kali/cluster-test/workspaces/xm-sync/tasks.json    118B
/home/kali/cluster-test/workspaces/xm-sync/notes/hello.txt 33B  -> "hello from the cluster workspace"
```

## 必须 TUN 才能做 / 验的部分（本轮未做，也不该假装做了）

1. **mesh 网段寻址**：`ping 10.14.14.2`、直接用 `https://10.14.14.2:17100` 访问对端 —— 需要 Windows 有
   `10.14.14.1` 的 TUN 网卡（当前没有），否则只能走 192.168.70.x。
2. **`[[peer]]` 写 mesh IP 引导**：no-tun 节点必须以 underlay IP 引导，mesh IP 引导需要 TUN。
3. **`port-forward` 不再需要** 这一条：只有在 TUN 下才有意义（no-tun 才需要转发/多地址回退）。
4. **跨网段（非同一 LAN）互联**：LAN 直连能覆盖的场景之外，需要 mesh 打洞/中继，即 TUN 或 smoltcp 方案。

## 复现

```powershell
# Windows：控制面 + agent（已由 scripts\cluster-up.ps1 起好）
# Kali：
cd ~/cluster-test/cluster-app && python3 -u -m cluster agent --node-id kali-node --port 17200 \
  --control https://192.168.70.1:18100 --tls-dir .state/tls --cert-name kali \
  --mesh-ip 192.168.70.145 --advertise https://192.168.70.145:17200 --plugins examples/plugins
# Windows 侧执行 .cache\crossmachine.py（本次脚本）
```