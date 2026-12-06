# 跨机集群操作手册（从零到跑通，再停干净）

面向：第一次在本机 + Kali 虚拟机之间起 cluster、跑 quorum 验收、然后**确认停干净**的人。
所有命令都在 Windows 仓库根目录 `S:\cluster` 下执行；期望输出取自 2026-12-06 实测。

> 一句话流程：`-Sync` → `-Up` → 跑测试 → `-Down` → **两条确认命令**。
> 最后一步不能省：`-Down` 曾经因为转义问题「看起来成功、其实没停」。

## 0. 拓扑与端口

| 角色 | 地址 | 端口 | 备注 |
|---|---|---|---|
| 副本 `xm-win` | `https://192.168.70.1:18502` | 18502 | Windows；UDP 指标 18510 |
| 副本 `xm-k1` | `https://192.168.70.145:18500` | 18500 | Kali |
| 副本 `xm-k2` | `https://192.168.70.145:18501` | 18501 | Kali；验收里被 kill 的那个 |
| Agent `xm-winnode` | `https://192.168.70.1:17600` | 17600 | 20 caps（含 `skill:winsys`） |
| Agent `xm-kalinode` | `https://192.168.70.145:17201` | 17201 | 20 caps（含 `skill:kalisys`） |
| UI 网关 | `http://127.0.0.1:18550` | 18550 | 工作区同步走它；token 在 `.state/ui-xq/token` |

三副本互为 peer，`quorum = (peers+1)//2 + 1 = 2`。全部 LAN + mTLS。

## 1. 前置检查（一次性）

```powershell
# 1) Windows 端证书
Get-ChildItem .state\tls | Select-Object Name
# 期望：ca.crt ca.key kali.* win.*（win.crt 的 SAN 必须含 192.168.70.1）

# 2) 免密 SSH 到 Kali（脚本全部依赖 BatchMode=yes）
ssh -o BatchMode=yes -o ConnectTimeout=8 kali@192.168.70.145 "echo ssh-ok; hostname"
# 期望：ssh-ok / kali

# 3) Kali 端仓库与证书
ssh kali@192.168.70.145 "ls -d ~/cluster-test/cluster-app && ls ~/cluster-test/cluster-app/.state/tls"
# 期望：目录存在；ca.crt kali.crt kali.key
```

## 2. 同步代码到 Kali

```powershell
powershell -ExecutionPolicy Bypass -File scripts\cross-quorum.ps1 -Sync
# 期望最后一行：synced
```

`-Sync` 打包 `cluster examples scripts pyproject.toml` 传到 `~/cluster-test/cluster-app` 解压，
**不动** Kali 的 `.state/`（证书和运行态保留）。

## 3. 起拓扑

```powershell
powershell -ExecutionPolicy Bypass -File scripts\cross-quorum.ps1 -Up
```

期望输出（三行都要在，且都是 `quorum=2`）：

```
[xq] 启动 Windows 副本 https://192.168.70.1:18502
[xq] 启动 Kali 两个副本 https://192.168.70.145:18500 / https://192.168.70.145:18501
[xq] 启动 Agent：Windows 17600 / Kali 17201
[xq] UI 网关 -> http://127.0.0.1:18550（工作区同步走它）
[xq] 各副本状态
https://192.168.70.1:18502  router xm-win peers=[...] quorum=2 ...
https://192.168.70.145:18500  router xm-k1 peers=[...] quorum=2 ...
https://192.168.70.145:18501  router xm-k2 peers=[...] quorum=2 ...
```

复核节点与能力（可选，但建议第一次跑时看一眼）：

```powershell
python -m cluster status --control "https://127.0.0.1:18502" --tls-dir .state\tls --cert-name win
# 期望：nodes 里 xm-kalinode / xm-winnode 都 alive=True、caps=20；
#       capabilities 里有 skill:kalisys 和 skill:winsys
```

## 4. 跑 quorum 验收

```powershell
python scripts\cross-quorum-test.py
```

期望：7 条断言全 PASS，末尾 `ALL PASS  ->  S:\cluster\.cache\cross-quorum2.json`

```
PASS  三副本 quorum=2
PASS  两节点均在线
PASS  稳态 9/9 任务 done
PASS  k2 副本已 kill
PASS  存活两副本仍 quorum=2
PASS  kill 后新任务仍 done（3/3）
PASS  同步负例不能报 done
```

耗时参考：稳态 0.4–1.3s/任务；kill 副本后首批任务 3.4–4.0s（对已死副本投票/对齐超时），
之后恢复。负例里 Kali 节点写 `/proc/...` 失败 → 该节点 `unreachable` → 整轮 `failed`。

**注意**：这个脚本每跑一次都会 kill 掉 `xm-k2`。要再跑，必须先 `-Up` 重新拉起。

## 5. 单副本掉线回收验收（另一条线，可选）

```powershell
powershell -ExecutionPolicy Bypass -File scripts\cross-node-recovery.ps1 -Sync -Up
python scripts\cross-node-recovery.py
# 期望：17 条断言 ALL PASS；kill Kali Agent 后 7.9–8.0s 任务被回收并由 Windows 节点接手 done
```

该脚本会自己复位拓扑（调 `-Up`），所以可以连跑多轮。

## 6. 停止

```powershell
powershell -ExecutionPolicy Bypass -File scripts\cross-quorum.ps1 -Down
# 期望：只有一行 kali-down（fuser 可能先打印被杀的 pid）
```

## 7. 确认停干净（**必做**）

```powershell
# Windows：端口
Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
  Where-Object { $_.LocalPort -in 17600,18500,18501,18502,18550,17201 } |
  Select-Object LocalPort,OwningProcess
# 期望：没有任何输出

# Windows：进程
(Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -match 'cluster (control|agent|ui)' } | Measure-Object).Count
# 期望：0
```

```bash
# Kali：进程与端口（在 Kali 上执行）
ps -eo pid,cmd | grep '[c]luster \(control\|agent\|ui\)' | wc -l   # 期望 0
ss -ltn | grep -E ':(18500|18501|17201)' | wc -l                  # 期望 0
```

Windows 一条命令完成同样检查：

```powershell
ssh kali@192.168.70.145 "ps -eo pid,cmd | grep '[c]luster \(control\|agent\|ui\)' | wc -l; ss -ltn | grep -E ':(18500|18501|17201)' | wc -l"
# 期望：两行都是 0
```

## 8. 远端命令通道自测（换机器/改脚本后先跑这个）

```powershell
powershell -ExecutionPolicy Bypass -File scripts\test-kali-sh.ps1        # 本地桩，不需要 Kali 在线
powershell -ExecutionPolicy Bypass -File scripts\test-kali-sh.ps1 -Live  # 真发一次
# 期望：各自 ALL PASS、exit 0
```

它盯的是两个历史坑：`$` 被 PowerShell 本地展开（`-Down` 停不掉的根因）、管道补 CR 导致
`ambiguous redirect`。实现集中在 [scripts/kali-sh.ps1](../scripts/kali-sh.ps1)，两个 ps1 都复用它。

## 9. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `bash: line 1: 1\r: ambiguous redirect` | PowerShell 管道给每行补 CR，`2>&1\r` 非法 | 远端必须 `tr -d '\r' \| bash -s`（`kali-sh.ps1` 已内置） |
| `-Down` 打印 kali-down 但 Kali 进程还在 | 到处写 `\$p`：PS 展开成空，远端成了 `fuser -k -9 \/tcp` | 用反引号 `` `$p ``；跑 `test-kali-sh.ps1` 防回归 |
| 副本状态全 `UNREACHABLE` | 端口没起 / 证书 SAN 不含该 IP / 防火墙 | `ss -ltn` 看端口；`python -m cluster status` 手工连；核对 `.state/tls/*.ext` |
| `skill:kalisys`/`winsys` 不存在，节点专属用例 60s 超时 | Agent 没带 `examples/plugins-extra/kali|win` | `-Up` 已内置；手工起时别漏 `--plugins` |
| `[Errno 98] Address already in use` / 起不来 | 旧进程还占着端口 | `fuser -k -9 <port>/tcp` 后重试；确认 `ss` 无监听 |
| 同步接口 400「工作区已存在」 | 工作区名固定、上次已建 | 用带随机后缀的名字（脚本已改） |
| 同步负例报「可用节点不足（1）」 | 目标根不可写 → 该节点 unreachable | 这是**预期**的负例结果，不是 bug |
| UI 探测 401 | 没带 token | 读 `.state/ui-xq/token`，请求头 `Authorization: Bearer <token>` |

## 10. 边界（别当成能做）

- **Windows TUN 未启用**：mesh 网段（10.14.14.x）不可用，全程走 192.168.70.x；启用需一次 UAC。
- **开机自启未注册**：重启后要手动跑 `-Up`（或 `scripts\cluster-up.ps1`）。
- **MCP sampling 是显式 mock**：协议往返真实，但不接真实模型。

相关：阈值与已知问题见 [docs/ops/known-issues.md](known-issues.md)；本次验收证据见
[docs/evidence/cross-quorum-20261206/](../evidence/cross-quorum-20261206/) 与
[docs/evidence/cross-node-recovery-20261206/](../evidence/cross-node-recovery-20261206/)。