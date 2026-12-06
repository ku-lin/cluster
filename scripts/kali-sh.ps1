# 远端命令下发的唯一入口（被 cross-quorum.ps1 / cross-node-recovery.ps1 / test-kali-sh.ps1 共用）
#
# 为什么单独抽出来：这里有两个反复踩过的坑，必须只实现一次、并且有自测盯着：
#   1) PowerShell 会给管道里的每一行自动补 CRLF，远端 bash 收到 `2>&1\r` 会报
#      "ambiguous redirect" —— 所以远端先 `tr -d '\r'` 再 `bash -s`。
#   2) 双引号字符串里写 `\$p` 不会传给远端：PowerShell 把 `\$p` 当成 `$p` 再展开成空，
#      远端收到的是 `fuser -k -9 /tcp`，静默失败（-Down 停不掉进程就是这么来的）。
#      要传字面量 `$` 必须用反引号：`$p。
#
# 约定：调用方传「bash 脚本正文」，不要自己加引号包裹；变量只在远端展开（用 `$ 转义）。

function Kali-Sh {
    param(
        [Parameter(Mandatory = $true)][string]$Script,
        [string]$KaliHost = "192.168.70.145",
        [string]$KaliUser = "kali",
        [int]$Port = 22,
        [string]$SshExe = "ssh"
    )
    $Script | & $SshExe -p $Port -o BatchMode=yes -o ConnectTimeout=8 "$KaliUser@$KaliHost" "tr -d '\r' | bash -s"
}