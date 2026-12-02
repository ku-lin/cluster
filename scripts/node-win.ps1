# L1+L2（Windows 侧）：启动控制面副本 + Node Agent（mTLS），并做健康检查
# 前提：已跑过 scripts\l0-win.ps1（mesh + port-forward 就绪）、证书在 $TlsDir
# 用法： powershell -ExecutionPolicy Bypass -File scripts\node-win.ps1
# 说明：服务用 scripts/start_bg.py 以脱离进程启动，PowerShell 退出不会带走它们。

param(
    [string]$TlsDir = ".state\tls",
    [string]$CertName = "win",
    [string]$ControlPort = "18100",
    [string]$AgentPort = "17100",
    [string]$MeshIp = "10.14.14.1",
    [string]$PeerControl = "https://192.168.70.145:18101",
    # 独立指标通道（可选）：MetricsUdpPort 给控制面开 UDP 入口；
    # MetricsUdp 形如 127.0.0.1:18110，让 Agent 只发 UDP 指标（不再走 /control/metrics）。
    [string]$MetricsUdpPort = "",
    [string]$MetricsUdp = "",
    # 单副本模式：不配 peer，quorum=1（本机独立集群/冒烟用）。
    [switch]$SingleReplica
)

$ErrorActionPreference = "Stop"
if ($SingleReplica) { $PeerControl = "" }
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$logs = Join-Path $Root ".state\logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

function Stop-Port($port) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conn) {
        $conn | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
            try { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } catch {}
        }
        Start-Sleep -Milliseconds 500
    }
}

Stop-Port $ControlPort
Stop-Port $AgentPort

$controlMetricsArgs = @()
if ($MetricsUdpPort) { $controlMetricsArgs += @("--metrics-udp-port", $MetricsUdpPort) }
# PeerControl 为空 = 单副本（quorum=1）；给了才加 --peers，避免生成空 peer。
$peerArgs = @()
if ($PeerControl) { $peerArgs += @("--peers", $PeerControl) }
Write-Host "[node-win] 控制面副本 -> https://0.0.0.0:$ControlPort (peer $(if ($PeerControl) { $PeerControl } else { 'none/单副本' }), udp $(if ($MetricsUdpPort) { $MetricsUdpPort } else { 'off' }))"
python scripts\start_bg.py (Join-Path $logs "control-win.log") python -u -m cluster control `
    --node-id win-router --port $ControlPort @peerArgs `
    --tls-dir $TlsDir --cert-name $CertName @controlMetricsArgs

Start-Sleep -Seconds 2

$agentMetricsArgs = @()
if ($MetricsUdp) { $agentMetricsArgs += @("--metrics-udp", $MetricsUdp) }
Write-Host "[node-win] Node Agent -> https://0.0.0.0:$AgentPort (mesh $MeshIp, metrics $(if ($MetricsUdp) { $MetricsUdp } else { 'http' }))"
python scripts\start_bg.py (Join-Path $logs "agent-win.log") python -u -m cluster agent `
    --node-id win-node --port $AgentPort `
    --control "https://127.0.0.1:$ControlPort" --control "https://192.168.70.145:18101" `
    --tls-dir $TlsDir --cert-name $CertName --mesh-ip $MeshIp --advertise "https://192.168.70.1:$AgentPort" `
    @agentMetricsArgs `
    --plugins examples/plugins --plugins examples/plugins-extra/win

Start-Sleep -Seconds 3
Write-Host "[node-win] 健康检查（走 mTLS）"
python -m cluster status --control "https://127.0.0.1:$ControlPort" --tls-dir $TlsDir --cert-name $CertName
