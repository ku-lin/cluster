$ErrorActionPreference = "Continue"
$out = "S:\cluster\docs\evidence\cluster-smoke-20261130\elevated-tun.txt"
$meta = "S:\cluster\docs\evidence\cluster-smoke-20261130\elevated-tun-meta.txt"
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$isAdmin = (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"started=$(Get-Date -Format o) admin=$isAdmin" | Out-File $meta -Encoding utf8
& "S:\cluster\scripts\l0-win.ps1" -UseTun *> $out
$code = $LASTEXITCODE
"exit_code=$code finished=$(Get-Date -Format o)" | Out-File $meta -Append -Encoding utf8
exit $code
