# CLUSTER-6 TUN 模式：代码已落，实机验收被管理员权限阻塞

> **2026-11-30 14:58 已解除**：用户确认 UAC，管理员脚本 `-UseTun` 成功；ping 3 次 0% 丢失，
> peer cost=p2p。解除证据见 [`../20261130T1455/README.md`](../20261130T1455/README.md)。
> 本文件保留为当时的 blocked 记录。

## 已落

- `scripts/l0-win.ps1` 新增 `-UseTun`：
  - 未显式给 `-Peer` 时，peer 自动用 mesh IP `tcp://10.14.14.2:11010`（不再是 underlay `192.168.70.145`）。
  - 生成 EasyTier 配置时不再写 `no_tun = true` / `use_smoltcp = true`，由 EasyTier 创建 Wintun 网卡。
  - 启动后自动执行 `ping -n 3 10.14.14.2`；不通则报错退出，不假装成功。
  - TUN 模式下忽略 `-WithForwards`（不再需要 port-forward）。
- 新增 `-ConfigOnly`：只生成配置、不启动，便于无管理员时复核配置内容。
- 非管理员执行 `-UseTun` 会在启动前直接拒绝（见 `tun-blocked-readable.txt`）。

## 配置对照

| 模式 | peer | flags |
|---|---|---|
| no-tun（默认，非管理员） | `tcp://192.168.70.145:11010` | `no_tun = true`、`use_smoltcp = true`、`need_p2p = true` |
| TUN（`-UseTun`） | `tcp://10.14.14.2:11010` | `need_p2p = true`（无 no_tun / use_smoltcp） |

原文：`win.notun.toml`、`win.tun.toml`；生成输出：`config-notun.utf8.txt`、`config-tun.utf8.txt`。

## 阻塞点（三件事）

1. **缺什么**：缺一次 Windows 管理员 / UAC 提权。当前进程不是管理员，无法创建 Wintun 网卡、写 mesh 路由；脚本在启动前就拒绝，不会留下半启动的 EasyTier。
2. **谁来做**：需要用户手工用「以管理员身份运行」的 PowerShell 执行一次（Agent 不能替用户点 UAC）。
3. **提权后怎么验**：

```powershell
# 1) 管理员 PowerShell，仓库根目录
powershell -ExecutionPolicy Bypass -File scripts\l0-win.ps1 -UseTun

# 期望看到：
#   [l0-win] 模式 = TUN（管理员）
#   [l0-win] TUN 验证：ping 10.14.14.2
#   来自 10.14.14.2 的回复: 字节=32 时间<1ms TTL=64  （3 次，0% 丢失）
#   [l0-win] TUN 验证通过：mesh IP 可达，port-forward 不再需要

# 2) 独立复核 peer
python -m cluster net status --json --out .state/evidence/net-win.json
# 期望：10.14.14.2 的 cost=p2p/direct（或 local），不是 relay

# 3) 可选：确认不再需要 port-forward
python -m cluster net forward --list
```

若 ping 不通：先确认 Kali 侧 `sudo bash scripts/l0-kali.sh` 已建 TUN、`10.14.14.2` 在 `ip addr` 里；再查 Windows 防火墙是否放行 ICMP 与 EasyTier 的 11010/tcp+udp。

## 当前结论

- 代码/配置/非管理员拒绝路径：已完成并有证据。
- `ping 10.14.14.2` 实际回显：**未取得**，因为当前进程无法提权。
- 任务板状态：保持 `todo`（或 blocked），不标 done。