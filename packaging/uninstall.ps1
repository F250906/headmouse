$ErrorActionPreference = "Stop"

$installRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$expectedRoot = Join-Path (Join-Path $env:LOCALAPPDATA "Programs") "HandsFreeControl"
if ([IO.Path]::GetFullPath($installRoot) -ne [IO.Path]::GetFullPath($expectedRoot)) {
    throw "为安全起见，只允许卸载标准安装目录：$expectedRoot"
}

Get-Process -Name "HandsFreeControl" -ErrorAction SilentlyContinue | Stop-Process -Force
$desktop = [Environment]::GetFolderPath("Desktop")
$programs = [Environment]::GetFolderPath("Programs")
$oldProductShortcut = ([char]0x514D).ToString() + ([char]0x624B).ToString() + `
    ([char]0x63A7).ToString() + ([char]0x5236).ToString() + ".lnk"
$oldGou2Shortcut = ([char]0x72D7).ToString() + ".2 " + $oldProductShortcut
$oldDemoShortcut = ([char]0x72D7).ToString() + ".2 " + `
    ([char]0x5934).ToString() + ([char]0x63A7).ToString() + `
    ([char]0x6F14).ToString() + ([char]0x793A).ToString() + ".lnk"
foreach ($shortcutName in @("头控鼠标.lnk", $oldProductShortcut, $oldGou2Shortcut, $oldDemoShortcut)) {
    Remove-Item -LiteralPath (Join-Path $desktop $shortcutName) -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $programs $shortcutName) -Force -ErrorAction SilentlyContinue
}
Remove-Item -LiteralPath "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\HandsFreeControl" -Recurse -Force -ErrorAction SilentlyContinue

$escapedRoot = $installRoot.Replace("'", "''")
$cleanup = "Start-Sleep -Seconds 2; Remove-Item -LiteralPath '$escapedRoot' -Recurse -Force"
Start-Process powershell.exe -WindowStyle Hidden -ArgumentList @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $cleanup
)
