# 摄像头诊断：权限状态 + 系统设备 + OpenCV 尝试
# 用法：在项目目录执行 .\tools\camera_diag.ps1

Write-Host "=== 1. 相机隐私权限（注册表） ===" -ForegroundColor Cyan
$base = "HKCU:\Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam"
if (Test-Path $base) {
    $v = (Get-ItemProperty $base -ErrorAction SilentlyContinue).Value
    Write-Host ("相机总开关: " + $(if ($v) { $v } else { "（未设置/默认）" }))
    $np = Join-Path $base "NonPackaged"
    if (Test-Path $np) {
        Write-Host "桌面应用记录："
        Get-ChildItem $np -ErrorAction SilentlyContinue | ForEach-Object {
            $val = (Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue).Value
            $last = (Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue).LastUsedTimeStop
            Write-Host ("  " + $_.PSChildName + " = " + $(if ($val) { $val } else { "（默认）" }))
        }
    } else {
        Write-Host "没有 NonPackaged 记录（可能从未授权过桌面应用）"
    }
} else {
    Write-Host "读不到相机隐私注册表项。" -ForegroundColor Yellow
}

Write-Host ""
Write-Host "=== 2. 系统识别的相机设备 ===" -ForegroundColor Cyan
try {
    Get-PnpDevice -Class Camera, Image -ErrorAction Stop |
        Select-Object Status, Class, FriendlyName |
        Format-Table -AutoSize | Out-String | Write-Host
} catch {
    Write-Host "（读取设备列表失败：$($_.Exception.Message)）" -ForegroundColor Yellow
}

Write-Host "=== 3. 可能占用摄像头的程序 ===" -ForegroundColor Cyan
$names = @("WeChat", "Weixin", "QQ", "Teams", "ms-teams", "Zoom", "Camera", "obs64", "chrome", "msedge", "firefox", "WindowsCamera")
$found = Get-Process -ErrorAction SilentlyContinue | Where-Object { $names -contains $_.ProcessName }
if ($found) {
    $found | Select-Object ProcessName, Id | Format-Table -AutoSize | Out-String | Write-Host
} else {
    Write-Host "没有发现常见占用程序。"
}

Write-Host "=== 4. OpenCV 逐个尝试 ===" -ForegroundColor Cyan
$py = Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "找不到 .venv，请先按 README 建环境。" -ForegroundColor Red
    exit 1
}
& $py (Join-Path $PSScriptRoot "camera_probe.py")

Write-Host ""
Write-Host "判读方法：" -ForegroundColor Yellow
Write-Host "  - 第1步 NonPackaged 里没有 python.exe，或总开关是 Deny → 去设置里允许桌面应用访问相机"
Write-Host "  - 第2步 没有 Camera 设备 → 驱动/硬件问题（Fn 开关、设备管理器感叹号）"
Write-Host "  - 第2步 有设备但第4步全失败 → 大概率被占用或隐私限制"
Read-Host "按回车退出"
