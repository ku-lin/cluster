# 跨机「执行节点真掉线 → 任务回收重派」拓扑：Windows 控制面 + Windows/Kali 两个 Agent
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\cross-node-recovery.ps1 -Sync   # 同步代码/插件到 Kali
#   powershell ... -Up        # 停止旧进程，起 Windows 控制面(18100) + Kali Agent(17200, node-ttl 3s)
#   powershell ... -Status    # 打印副本/节点/任务概览
#   powershell ... -WinAgent  # 起 Windows Agent(17100)（验收脚本会在需要时自己调它）
#   powershell ... -Down      # 停掉全部
#
# 说明：
#   - 控制面单副本 quorum=1（掉线回收是控制面本地逻辑，不需要多副本）。
#   - Kali Agent 用 --node-ttl 3（1s 心跳容忍 3 次丢包），让「掉线判定」落在秒级；
#     生产默认 15s。回收时刻 = max(node_ttl, task_stale_s)，详见 docs/ops/known-issues.md。
#   - 全部 LAN + mTLS，不依赖 TUN。

param(
    [switch]$Sync,
    [switch]$Up,
    [switch]$Down,
    [switch]$Status,
    [switch]$WinAgent,
    [string]$TlsDir = ".state\tls",
    [string]$CertName = "win",
    [string]$KaliHost = "192.168.70.145",
    [string]$KaliUser = "kali",
    [string]$KaliApp = "~/cluster-test/cluster-app",
    [int]$ControlPort = 18100,
    [int]$WinAgentPort = 17100,
    [int]$KaliAgentPort = 17200,
    [double]$KaliNodeTtl = 4,
    [double]$KaliHeartbeat = 1
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$logs = Join-Path $Root ".state\logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

$CtrlUrl = "https://192.168.70.1:$ControlPort"
$KaliUrl = "https://${KaliHost}:$KaliAgentPort"

function Stop-Port([int]$port) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conn) {
        $conn | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
            try { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } catch {}
        }
        Start-Sleep -Milliseconds 500
    }
}

# Kali-Sh 的实现放在 kali-sh.ps1（CR 与 `$ 两个坑的修法都在那里）；这里只绑定本脚本的 host/user
. (Join-Path $PSScriptRoot "kali-sh.ps1")
$_kaliShCore = ${function:Kali-Sh}
function Kali-Sh([string]$script) { & $_kaliShCore -Script $script -KaliHost $KaliHost -KaliUser $KaliUser }

function Start-WinAgent {
    Stop-Port $WinAgentPort
    python scripts\start_bg.py (Join-Path $logs "rec-agent-win.log") python -u -m cluster agent `
        --node-id rec-winnode --port $WinAgentPort `
        --control "https://127.0.0.1:$ControlPort" `
        --tls-dir $TlsDir --cert-name $CertName `
        --mesh-ip 192.168.70.1 --advertise "https://192.168.70.1:$WinAgentPort" `
        --plugins examples/plugins --worker-cpu-s 180 --watchdog-stuck-s 180 | Out-Null
}

if ($Sync) {
    Write-Host "[rec] 同步 cluster/examples/scripts 到 Kali $KaliApp"
    $tar = Join-Path $Root ".cache\xq-sync.tar.gz"
    New-Item -ItemType Directory -Force -Path (Split-Path $tar) | Out-Null
    tar -czf $tar cluster examples scripts pyproject.toml
    scp -o BatchMode=yes -o ConnectTimeout=8 $tar "${KaliUser}@${KaliHost}:/tmp/xq-sync.tar.gz" | Out-Null
    Kali-Sh "cd $KaliApp && tar -xzf /tmp/xq-sync.tar.gz && echo synced"
}

if ($Up) {
    Write-Host "[rec] 控制面 -> $CtrlUrl（单副本 quorum=1）"
    Stop-Port $ControlPort
    python scripts\start_bg.py (Join-Path $logs "rec-control.log") python -u -m cluster control `
        --node-id rec-win --port $ControlPort --tls-dir $TlsDir --cert-name $CertName `
        --metrics-udp-port 18110 | Out-Null
    Start-Sleep -Seconds 2

    Write-Host "[rec] Kali Agent -> $KaliUrl（心跳 ${KaliHeartbeat}s / node-ttl ${KaliNodeTtl}s）"
    Kali-Sh "cd $KaliApp && fuser -k -9 17200/tcp 2>/dev/null || true; sleep 0.5; setsid -f python3 -u -m cluster agent --node-id rec-kalinode --port $KaliAgentPort --control https://192.168.70.1:$ControlPort --tls-dir .state/tls --cert-name kali --mesh-ip 192.168.70.145 --advertise https://192.168.70.145:$KaliAgentPort --plugins examples/plugins --worker-cpu-s 180 --watchdog-stuck-s 180 --heartbeat-interval $KaliHeartbeat --node-ttl $KaliNodeTtl > .state/logs/rec-agent-kali.log 2>&1"
    Start-Sleep -Seconds 3
}

if ($WinAgent) { Write-Host "[rec] Windows Agent -> :$WinAgentPort"; Start-WinAgent; Start-Sleep -Seconds 2 }

if ($Status -or $Up) {
    Write-Host "[rec] 状态"
    python -m cluster status --control "https://127.0.0.1:$ControlPort" --tls-dir $TlsDir --cert-name $CertName
}

if ($Down) {
    Write-Host "[rec] 停止"
    Stop-Port $ControlPort
    Stop-Port $WinAgentPort
    Kali-Sh "fuser -k -9 17200/tcp 2>/dev/null || true; echo kali-agent-down"
}
