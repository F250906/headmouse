$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$bootstrap = Join-Path $projectRoot "tools\desktop_bootstrap.ps1"
$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutName = ([char]0x5934).ToString() + ([char]0x63A7).ToString() + `
    ([char]0x9F20).ToString() + ([char]0x6807).ToString() + `
    ([char]0x5B89).ToString() + ([char]0x5168).ToString() + `
    ([char]0x9884).ToString() + ([char]0x89C8).ToString() + ".lnk"
$shortcutPath = Join-Path $desktop $shortcutName
$controlName = ([char]0x5934).ToString() + ([char]0x63A7).ToString() + `
    ([char]0x9F20).ToString() + ([char]0x6807).ToString() + ".lnk"
$controlShortcutPath = Join-Path $desktop $controlName
# Keep a versioned icon filename. Explorer can otherwise retain the previous
# shortcut icon indefinitely even after the ICO bytes and IconLocation change.
$handsFreeIcon = Join-Path $projectRoot "assets\handsfree-winged-v2.ico"
$desktopHandsFreeIcon = Join-Path $desktop ".head-control-icon-v1.ico"

if (-not (Test-Path -LiteralPath $powershell)) {
    throw "Windows PowerShell not found: $powershell"
}
if (-not (Test-Path -LiteralPath $bootstrap)) {
    throw "Desktop bootstrap not found: $bootstrap"
}
if (-not (Test-Path -LiteralPath $handsFreeIcon)) {
    throw "Hands-free icon not found: $handsFreeIcon"
}

# Keep the shortcut's icon beside the shortcut itself.  Explorer has proved
# unreliable when resolving a custom ICO through this project's spaced path.
Copy-Item -LiteralPath $handsFreeIcon -Destination $desktopHandsFreeIcon -Force
[System.IO.File]::SetAttributes(
    $desktopHandsFreeIcon,
    [System.IO.FileAttributes]::Hidden
)

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $powershell
$shortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $bootstrap + '"'
$shortcut.WorkingDirectory = $projectRoot
$shortcut.Description = "头控鼠标安全预览"
$shortcut.IconLocation = "$env:SystemRoot\System32\imageres.dll,67"
$shortcut.Save()

$controlShortcut = $shell.CreateShortcut($controlShortcutPath)
$controlShortcut.TargetPath = $powershell
$controlShortcut.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $bootstrap + '" -Control'
$controlShortcut.WorkingDirectory = $projectRoot
$controlShortcut.Description = "头控鼠标：使用头部与表情控制鼠标"
$controlShortcut.IconLocation = '"' + $desktopHandsFreeIcon + '",0'
$controlShortcut.Save()

Write-Host "Created: $shortcutPath"
Write-Host "Created: $controlShortcutPath"
