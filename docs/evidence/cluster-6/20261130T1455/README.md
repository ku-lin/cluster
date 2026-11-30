# CLUSTER-6 TUN：已解 blocked（2026-11-30 14:58）

## 触发与确认

- 触发方式：`Start-Process powershell -Verb RunAs` 拉起 `elevated-wrapper.ps1`，wrapper 内再执行
  `scripts/l0-win.ps1 -UseTun` 并把输出重定向到 `elevated-run.txt`。
- UAC：`elevated-meta.txt` 记录 `admin=True`、`started=2026-11-30T14:58:11`、
  `exit_code=0`、`finished=2026-11-30T14:58:24`。**用户确实在屏幕上确认了提权**。
- 说明：`elevated-run.txt` 是 PowerShell 5.1 的混合编码（UTF-8 头 + 原生命令 UTF-16 输出），
  保留原始文件；可读回显以 `ping.txt` / `easytier-peer.txt` / `net-win-tun.json` 为准。

## 实测结果

| 验收点 | 结果 | 证据 |
|---|---|---|
| TUN 启动（管理员） | `admin=True`，`exit_code=0`；配置无 `no_tun/use_smoltcp` | `elevated-meta.txt`、`win.tun.active.toml` |
| peer 用 mesh IP | `[[peer]] uri="tcp://10.14.14.2:11010"` | `win.tun.active.toml` |
| ping 10.14.14.2 | 3 发 3 收，**0% loss**，1ms/<1ms | `ping.txt` |
| peer cost | `10.14.14.2 kali cost=p2p lat=0.55ms tunnel=tcp` | `easytier-peer.txt`、`net-win-tun.json` |
| 不再需要 port-forward | `[]` | `port-forwards.txt` |
| Kali 侧 | `tun0 10.14.14.2/24`，easytier-core 运行 | 本次 ssh 实测 |

## 复现

```powershell
# 管理员 PowerShell（UAC 一次）
powershell -ExecutionPolicy Bypass -File scripts\l0-win.ps1 -UseTun
ping -n 3 10.14.14.2
python -m cluster net status --json
```

Kali 侧需先 `sudo bash scripts/l0-kali.sh`（本次已跑，tun0=10.14.14.2）。

## 结论

CLUSTER-6 从 blocked 改为 **done**：提权、TUN、mesh IP peer、ping 0% 丢失、p2p、无 port-forward 均实测通过。