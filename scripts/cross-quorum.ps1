# 跨机 quorum 拓扑：Windows 1 副本 + Kali 2 副本（quorum=2）
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\cross-quorum.ps1 -Up
#   powershell -ExecutionPolicy Bypass -File scripts\cross-quorum.ps1 -Status
#   powershell -ExecutionPolicy Bypass -File scripts\cross-quorum.ps1 -KillReplica k2
#   powershell -ExecutionPolicy Bypass -File scripts\cross-quorum.ps1 -Down
#
# 拓扑（全部走 LAN，不需要 TUN）：
#   Windows 192.168.70.1:18502   node-id xm-win   （本机控制面副本）
#   Kali    192.168.70.145:18500 node-id xm-k1
#   Kali    192.168.70.145:18501 node-id xm-k2
#   Agent   Windows 17600 (xm-winnode) / Kali 17201 (xm-kalinode)，注册到上面三个副本
#
# 前置：Kali 上仓库在 ~/cluster-test/cluster-app，证书 .state/tls/kali.*；本机 .state/tls/win.*

param(
    [switch]$Up,
    [switch]$Status,
    [switch]$Down,
    [string]$KillReplica = "",
    [string]$TlsDir = ".state\tls",
    [string]$CertName = "win",
    [string]$KaliHost = "192.168.70.145",
    [string]$KaliUser = "kali",
    [string]$KaliApp = "~/cluster-test/cluster-app",
    [int]$WinPort = 18502,
    [int]$K1Port = 18500,
    [int]$K2Port = 18501,
    [int]$WinAgentPort = 17600,
    [int]$KaliAgentPort = 17201,
    [int]$MetricsUdpPort = 18510,
    [int]$UiPort = 18550
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$logs = Join-Path $Root ".state\logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

$WinUrl = "https://192.168.70.1:$WinPort"
$K1Url = "https://${KaliHost}:$K1Port"
$K2Url = "https://${KaliHost}:$K2Port"

function Stop-Port([int]$port) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conn) {
        $conn | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
            try { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } catch {}
        }
        Start-Sleep -Milliseconds 400
    }
}

function Kali-Sh([string]$script) {
    # 用 stdin 把脚本喂给远端 bash，避免引号/glob 被外层 shell（zsh）先解释
    $script | ssh -o BatchMode=yes -o ConnectTimeout=8 "$KaliUser@$KaliHost" "tr -d '\r' | bash -s"
}

if ($Up) {
    Write-Host "[xq] 启动 Windows 副本 $WinUrl"
    Stop-Port $WinPort
    python scripts\start_bg.py (Join-Path $logs "xq-win.log") python -u -m cluster control `
        --node-id xm-win --port $WinPort --peers $K1Url --peers $K2Url `
        --metrics-udp-port $MetricsUdpPort --tls-dir $TlsDir --cert-name $CertName | Out-Null

    Write-Host "[xq] 启动 Kali 两个副本 $K1Url / $K2Url"
    Kali-Sh "cd $KaliApp && for p in $K1Port $K2Port $KaliAgentPort; do fuser -k -9 \$p/tcp 2>/dev/null; done; for i in 1 2 3 4 5 6 7 8 9 10; do ss -ltn | grep -q \":\$KaliAgentPort \" || break; sleep 1; done; echo ports-checked"
    Kali-Sh "cd $KaliApp && setsid -f python3 -u -m cluster control --node-id xm-k1 --port $K1Port --peers $WinUrl --peers $K2Url --metrics-udp-port $MetricsUdpPort --tls-dir .state/tls --cert-name kali > .state/logs/xq-k1.log 2>&1"
    Kali-Sh "cd $KaliApp && setsid -f python3 -u -m cluster control --node-id xm-k2 --port $K2Port --peers $WinUrl --peers $K1Url --tls-dir .state/tls --cert-name kali > .state/logs/xq-k2.log 2>&1"
    Start-Sleep -Seconds 6

    Write-Host "[xq] 启动 Agent：Windows $WinAgentPort / Kali $KaliAgentPort"
    Stop-Port $WinAgentPort
    $env:CLUSTER_WORKER_SELFTEST = "1"
    python scripts\start_bg.py (Join-Path $logs "xq-winnode.log") python -u -m cluster agent `
        --node-id xm-winnode --port $WinAgentPort `
        --control "https://127.0.0.1:$WinPort" --control $K1Url --control $K2Url `
        --tls-dir $TlsDir --cert-name $CertName --mesh-ip 192.168.70.1 --advertise "https://192.168.70.1:$WinAgentPort" `
        --plugins examples/plugins --plugins examples/plugins-extra/win --worker-cpu-s 180 --watchdog-stuck-s 180 --metrics-udp "127.0.0.1:$MetricsUdpPort" | Out-Null
    Remove-Item Env:CLUSTER_WORKER_SELFTEST -ErrorAction SilentlyContinue

    Kali-Sh "cd $KaliApp && CLUSTER_WORKER_SELFTEST=1 setsid -f python3 -u -m cluster agent --node-id xm-kalinode --port $KaliAgentPort --control https://192.168.70.1:$WinPort --control $K1Url --control $K2Url --tls-dir .state/tls --cert-name kali --mesh-ip 192.168.70.145 --advertise https://192.168.70.145:$KaliAgentPort --plugins examples/plugins --plugins examples/plugins-extra/kali --worker-cpu-s 180 --watchdog-stuck-s 180 --metrics-udp 192.168.70.1:$MetricsUdpPort > .state/logs/xq-kalinode.log 2>&1"
    Start-Sleep -Seconds 8

    Write-Host "[xq] UI 网关 -> http://127.0.0.1:$UiPort（工作区同步走它）"
    Stop-Port $UiPort
    python scripts\start_bg.py (Join-Path $logs "xq-ui.log") python -u -m cluster ui `
        --control "https://127.0.0.1:$WinPort" --tls-dir $TlsDir --cert-name $CertName `
        --port $UiPort --state-dir ".state\ui-xq" | Out-Null
    Start-Sleep -Seconds 3
}

if ($KillReplica) {
    switch ($KillReplica) {
        "k1" { Kali-Sh "pid=\$(ss -ltnp | grep ':$K1Port' | grep -o 'pid=[0-9]*' | cut -d= -f2 | head -1); [ -n \"\$pid\" ] && kill -9 \$pid; echo killed-k1 \$pid" }
        "k2" { Kali-Sh "pid=\$(ss -ltnp | grep ':$K2Port' | grep -o 'pid=[0-9]*' | cut -d= -f2 | head -1); [ -n \"\$pid\" ] && kill -9 \$pid; echo killed-k2 \$pid" }
        "win" { Stop-Port $WinPort; Write-Host "[xq] 已 kill Windows 副本 $WinPort" }
        default { throw "KillReplica 只能是 k1 / k2 / win" }
    }
    Start-Sleep -Seconds 2
}

if ($Status -or $Up -or $KillReplica) {
    Write-Host "[xq] 各副本状态"
    foreach ($u in @($WinUrl, $K1Url, $K2Url)) {
        $line = python -m cluster status --control $u --tls-dir $TlsDir --cert-name $CertName 2>&1 | Select-Object -First 1
        if (-not $line) { $line = "UNREACHABLE" }
        "$u  $line"
    }
}

if ($Down) {
    Write-Host "[xq] 停止跨机拓扑"
    Stop-Port $WinPort
    Stop-Port $WinAgentPort
    Stop-Port $UiPort
    Kali-Sh "cd $KaliApp && for p in $K1Port $K2Port $KaliAgentPort; do pid=\$(ss -ltnp | grep \":\$p\" | grep -o 'pid=[0-9]*' | cut -d= -f2 | head -1); [ -n \"\$pid\" ] && kill -9 \$pid; done; echo kali-down"
}