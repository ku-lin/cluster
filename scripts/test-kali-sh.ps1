# Kali-Sh 自测：把「远端命令真的带着 $ 变量到对面」这件事钉死。
#
# 背景（两次都踩过）：
#   1) PowerShell 双引号里写 `\$p`，请先被 PS 展开一次再送远端 —— 结果是 `fuser -k -9 /tcp`，
#      远端静默失败，`-Down` 看起来成功、进程还在跑。要字面量必须写反引号：`$p。
#   2) PowerShell 管道给每行补 CRLF，远端 bash 收到 `2>&1\r` 会报 ambiguous redirect。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\test-kali-sh.ps1          # 本地桩，不需要 Kali 在线
#   powershell -ExecutionPolicy Bypass -File scripts\test-kali-sh.ps1 -Live    # 真发一次到 Kali
param(
    [switch]$Live,
    [string]$KaliHost = "192.168.70.145",
    [string]$KaliUser = "kali"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "kali-sh.ps1")

$script:fail = 0
function Check([string]$name, [bool]$ok, [string]$detail = "") {
    if ($ok) { Write-Host "  PASS  $name  $detail" } else { Write-Host "  FAIL  $name  $detail" -ForegroundColor Red; $script:fail++ }
}

if (-not $Live) {
    Write-Host "== 本地桩：只验证「下发的字节」是否符合预期 =="

    # 用同名函数顶掉 ssh，把 stdin 与参数截下来
    function global:ssh {
        $global:__capArgs = @($args)
        $global:__capText = (@($input) -join "`n")
    }

    $K1Port = 18500; $K2Port = 18501; $KaliAgentPort = 17201
    # 写法与 cross-quorum.ps1 -Down 完全一致：只有 `$p 是转义过的
    $down = "for p in $K1Port $K2Port $KaliAgentPort; do fuser -k -9 `$p/tcp 2>/dev/null; done; echo kali-down"
    Kali-Sh -Script $down -KaliHost $KaliHost -KaliUser $KaliUser

    $capText = [string]$global:__capText
    $capArgs = ($global:__capArgs -join " ")

    Check "ssh 参数带 tr -d CR 再 bash -s" ($capArgs -match 'tr -d' -and $capArgs -match 'bash -s') $capArgs
    Check "字面量 `$p 原样到达远端" ($capText -match [regex]::Escape('fuser -k -9 $p/tcp')) $capText
    Check "端口在本地展开成实际值" ($capText -match '18500' -and $capText -match '18501' -and $capText -match '17201') ""
    Check "没有把变量展开成空（不能出现 '\<空>/tcp'）" (-not ($capText -match [regex]::Escape('\/tcp'))) ""

    # 负控：演示错误写法会被抓住（`\$p` 被 PS 吃掉，只剩反斜杠 + /tcp）
    $buggy = "for p in $K1Port; do fuser -k -9 \$p/tcp; done"
    Kali-Sh -Script $buggy -KaliHost $KaliHost -KaliUser $KaliUser
    $buggyText = [string]$global:__capText
    Check "负控：错误写法确实产生空变量（自测能抓到）" ($buggyText -match [regex]::Escape('fuser -k -9 \/tcp')) $buggyText
    Check "负控：正确写法不会触发同样的空变量" (-not ($capText -match [regex]::Escape('\/tcp'))) ""
}
else {
    Write-Host "== 真机：$KaliUser@$KaliHost =="

    # 远端变量展开：$p 必须在远端循环里取值
    $out = (Kali-Sh -Script 'for p in 1 2; do echo got-$p; done' -KaliHost $KaliHost -KaliUser $KaliUser) -join "`n"
    Check "远端展开 \$p（got-1 / got-2）" ($out -match 'got-1' -and $out -match 'got-2') $out.Trim()

    # 带重定向：没有 tr -d '\r' 时这里会 ambiguous redirect
    $out2 = (Kali-Sh -Script 'echo redirect-ok > /tmp/kali-sh-test.log 2>&1; echo rc=$?; cat /tmp/kali-sh-test.log' -KaliHost $KaliHost -KaliUser $KaliUser) -join "`n"
    Check "重定向不报 ambiguous redirect" ($out2 -match 'redirect-ok' -and $out2 -match 'rc=0') $out2.Trim()

    # 与 -Down 同构的循环：用两个没人用的端口，只验证语法与变量展开
    $out3 = (Kali-Sh -Script "for p in 65530 65531; do fuser -k -9 `$p/tcp 2>/dev/null; done; echo down-loop-ok" -KaliHost $KaliHost -KaliUser $KaliUser) -join "`n"
    Check "-Down 同构循环可执行" ($out3 -match 'down-loop-ok') $out3.Trim()

    Kali-Sh -Script 'rm -f /tmp/kali-sh-test.log' -KaliHost $KaliHost -KaliUser $KaliUser | Out-Null
}

if ($script:fail -eq 0) { Write-Host "`nALL PASS"; exit 0 } else { Write-Host "`n$($script:fail) FAILED" -ForegroundColor Red; exit 1 }