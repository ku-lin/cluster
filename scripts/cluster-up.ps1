# 一键恢复本机 cluster 运行面（低层服务 + UI 网关），供关机/重启后使用
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\cluster-up.ps1
#   powershell ... -Port 18100 -UiPort 18150 -MetricsUdpPort 18110 -MetricsUdp 127.0.0.1:18110
#
# 说明：
#   - 只启动 cluster 侧进程（控制面 / Agent / UI 网关），不碰 DSH 客户端本身。
#   - 单副本 quorum=1（本机独立集群）；要接对端副本用 node-win.ps1 -PeerControl。
#   - 想开机自启，请自行把本脚本注册为计划任务/服务（脚本不擅自改系统配置）。

param(
    [string]$TlsDir = ".state\tls",
    [string]$CertName = "win",
    [int]$Port = 18100,
    [int]$AgentPort = 17100,
    [int]$UiPort = 18150,
    [int]$MetricsUdpPort = 18110,
    [string]$MetricsUdp = "127.0.0.1:18110"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "[cluster-up] 1/3 控制面 + Agent（单副本，UDP $MetricsUdpPort）"
powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "node-win.ps1") `
    -SingleReplica -ControlPort "$Port" -AgentPort "$AgentPort" `
    -TlsDir $TlsDir -CertName $CertName `
    -MetricsUdpPort "$MetricsUdpPort" -MetricsUdp $MetricsUdp

Write-Host "[cluster-up] 2/3 UI 网关 -> http://127.0.0.1:$UiPort"
$conn = Get-NetTCPConnection -LocalPort $UiPort -State Listen -ErrorAction SilentlyContinue
if ($conn) {
    $conn | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
        try { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } catch {}
    }
    Start-Sleep -Milliseconds 500
}
python scripts\start_bg.py (Join-Path $Root ".state\logs\ui.log") python -u -m cluster ui `
    --control "https://127.0.0.1:$Port" --tls-dir $TlsDir --cert-name $CertName --port $UiPort
Start-Sleep -Seconds 3

Write-Host "[cluster-up] 3/3 自检"
$listen = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalPort -in @($Port, $AgentPort, $UiPort) } |
    Select-Object LocalPort, OwningProcess | Sort-Object LocalPort
$listen | Format-Table -AutoSize
$udp = Get-NetUDPEndpoint -LocalPort $MetricsUdpPort -ErrorAction SilentlyContinue
if ($udp) { Write-Host "[cluster-up] UDP 指标在听：0.0.0.0:$MetricsUdpPort (pid $($udp.OwningProcess))" }
else { Write-Warning "[cluster-up] UDP $MetricsUdpPort 未监听，检查控制面日志" }
if (-not $listen) { throw "[cluster-up] 没有监听端口，启动失败（看 .state/logs/）" }
Write-Host "[cluster-up] 完成。数据面：https://127.0.0.1:$Port  面板：http://127.0.0.1:$UiPort"