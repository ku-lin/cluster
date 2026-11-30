$ErrorActionPreference = "Continue"
$out = "S:\cluster\docs\evidence\cluster-6\20261130T1455\elevated-run.txt"
$meta = "S:\cluster\docs\evidence\cluster-6\20261130T1455\elevated-meta.txt"
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$isAdmin = (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"started=$(Get-Date -Format o) user=$($id.Name) admin=$isAdmin" | Out-File $meta -Encoding utf8
"=== elevated run $(Get-Date -Format o) admin=$isAdmin ===" | Out-File $out -Encoding utf8
& "S:\cluster\scripts\l0-win.ps1" -UseTun *>> $out
$code = $LASTEXITCODE
"=== exit_code=$code finished=$(Get-Date -Format o) ===" | Out-File $out -Append -Encoding utf8
"exit_code=$code finished=$(Get-Date -Format o)" | Out-File $meta -Append -Encoding utf8
exit $code
