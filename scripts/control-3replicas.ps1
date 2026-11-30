# L2 3-replica bare-metal launcher (CLUSTER-10)
# Starts three control-plane replicas on localhost, each peering with the other two.
# Usage: powershell -ExecutionPolicy Bypass -File scripts\control-3replicas.ps1
#        powershell ... -WithAgent   # also start a local agent registered to all three
# Quorum is 2 of 3; killing one replica must still allow claims.

param(
    [int]$BasePort = 18200,
    [string]$TlsDir = ".state\tls",
    [string]$CertName = "win",
    [switch]$WithAgent,
    [int]$AgentPort = 17500
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$logs = Join-Path $Root ".state\logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

function Stop-Port([int]$port) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conn) {
        $conn | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
            try { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } catch {}
        }
        Start-Sleep -Milliseconds 300
    }
}

$ports = @($BasePort, ($BasePort + 1), ($BasePort + 2))
$names = @("ctl-a", "ctl-b", "ctl-c")
foreach ($p in $ports) { Stop-Port $p }
if ($WithAgent) { Stop-Port $AgentPort }

for ($i = 0; $i -lt 3; $i++) {
    $port = $ports[$i]
    $peerPorts = $ports | Where-Object { $_ -ne $port }
    $peerArgs = @()
    foreach ($pp in $peerPorts) { $peerArgs += @("--peers", "https://127.0.0.1:$pp") }
    $log = Join-Path $logs ("control-3rep-" + $names[$i] + ".log")
    Write-Host "[3rep] $($names[$i]) -> https://127.0.0.1:$port peers=$($peerPorts -join ',')"
    $cmdArgs = @("scripts\start_bg.py", $log, "python", "-u", "-m", "cluster", "control",
              "--node-id", $names[$i], "--port", "$port",
              "--tls-dir", $TlsDir, "--cert-name", $CertName) + $peerArgs
    & python @cmdArgs | Out-Null
}

Start-Sleep -Seconds 3

if ($WithAgent) {
    $log = Join-Path $logs "agent-3rep.log"
    Write-Host "[3rep] agent -> https://127.0.0.1:$AgentPort"
    $cmdArgs = @("scripts\start_bg.py", $log, "python", "-u", "-m", "cluster", "agent",
              "--node-id", "node-3rep", "--port", "$AgentPort",
              "--tls-dir", $TlsDir, "--cert-name", $CertName,
              "--mesh-ip", "127.0.0.1", "--advertise", "https://127.0.0.1:$AgentPort",
              "--plugins", "examples/plugins")
    foreach ($p in $ports) { $cmdArgs += @("--control", "https://127.0.0.1:$p") }
    & python @cmdArgs | Out-Null
    Start-Sleep -Seconds 3
}

Write-Host "[3rep] listeners:"
Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalPort -in $ports -or ($WithAgent -and $_.LocalPort -eq $AgentPort) } |
    Select-Object LocalAddress, LocalPort, OwningProcess | Sort-Object LocalPort | Format-Table -AutoSize

Write-Host "[3rep] health (control/state quorum):"
foreach ($p in $ports) {
    python -m cluster status --control "https://127.0.0.1:$p" --tls-dir $TlsDir --cert-name $CertName |
        Select-Object -First 2 | ForEach-Object { "  :$p $_" }
}

Write-Host "[3rep] done. To kill one replica: Stop-Process -Id (Get-NetTCPConnection -LocalPort $($ports[1]) -State Listen).OwningProcess -Force"


