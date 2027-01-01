param(
    [switch]$SkipFreeze
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$appName = "HandsFreeControl"
$portableRoot = Join-Path $root "release\portable\$appName"
$releaseRoot = Join-Path $root "release"
$buildRoot = Join-Path $root "build"

& $python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "缺少 PyInstaller。请先安装 requirements-build.txt 中的构建依赖。"
}

if (-not $SkipFreeze) {
    $env:TEMP = Join-Path $root ".build-tmp"
    $env:TMP = $env:TEMP
    New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
    & $python -m PyInstaller --noconfirm --clean --onedir --windowed `
        --name $appName `
        --icon (Join-Path $root "assets\handsfree-winged.ico") `
        --add-data ((Join-Path $root "assets\handsfree-winged.png") + ";assets") `
        --add-data ((Join-Path $root "assets\handsfree-winged.ico") + ";assets") `
        --add-data ((Join-Path $root "models\face_landmarker.task") + ";models") `
        --add-data ((Join-Path $root "docs\USER_GUIDE.md") + ";docs") `
        --hidden-import "app.ui.main_window" `
        --hidden-import "tools.head_demo" `
        --collect-data "mediapipe" `
        --collect-binaries "mediapipe" `
        --distpath (Join-Path $root "release\portable") `
        --workpath (Join-Path $root "build\pyinstaller") `
        --specpath $root `
        (Join-Path $root "tools\packaged_main.pyw")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 构建失败。" }
}

Copy-Item -LiteralPath (Join-Path $root "packaging\uninstall.cmd") -Destination $portableRoot -Force
Copy-Item -LiteralPath (Join-Path $root "packaging\uninstall.ps1") -Destination $portableRoot -Force

$selfTest = Join-Path $buildRoot "package-self-test.json"
$process = Start-Process -FilePath (Join-Path $portableRoot "$appName.exe") `
    -ArgumentList @("--self-test", ('"' + $selfTest + '"')) `
    -WorkingDirectory $portableRoot -PassThru -Wait
if ($process.ExitCode -ne 0) {
    throw "冻结程序自检失败：$selfTest"
}

New-Item -ItemType Directory -Force -Path $releaseRoot | Out-Null
$portableZip = Join-Path $releaseRoot "头控鼠标-便携版.zip"
$archiveError = $null
for ($attempt = 1; $attempt -le 5; $attempt++) {
    try {
        if (Test-Path -LiteralPath $portableZip) {
            Remove-Item -LiteralPath $portableZip -Force
        }
        Compress-Archive -LiteralPath $portableRoot -DestinationPath $portableZip -CompressionLevel Optimal -ErrorAction Stop
        $archiveError = $null
        break
    }
    catch {
        $archiveError = $_
        if ($attempt -lt 5) {
            Start-Sleep -Seconds 1
        }
    }
}
if ($null -ne $archiveError) {
    throw "便携版压缩失败：$($archiveError.Exception.Message)"
}

$installerBuild = Join-Path $buildRoot "installer"
New-Item -ItemType Directory -Force -Path $installerBuild | Out-Null
$payloadZip = Join-Path $installerBuild "HandsFreeControl.zip"
Copy-Item -LiteralPath $portableZip -Destination $payloadZip -Force
$compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path -LiteralPath $compiler)) {
    throw "找不到 Windows .NET Framework C# 编译器。"
}
$setupAscii = Join-Path $installerBuild "HandsFreeControl-Setup.exe"
$resourceArg = $payloadZip + ",HandsFreeControl.Payload.zip"
& $compiler /nologo /target:winexe /platform:x64 /optimize+ `
    ("/win32icon:" + (Join-Path $root "assets\handsfree-winged.ico")) `
    ("/out:" + $setupAscii) `
    ("/resource:" + $resourceArg) `
    /reference:System.Windows.Forms.dll `
    /reference:System.Drawing.dll `
    /reference:System.IO.Compression.dll `
    /reference:System.IO.Compression.FileSystem.dll `
    /reference:Microsoft.CSharp.dll `
    (Join-Path $root "packaging\Installer.cs")
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $setupAscii)) {
    throw "原生安装程序构建失败。"
}

$installerTest = Join-Path $buildRoot ("installer-self-test-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $installerTest | Out-Null
try {
    $installerProcess = Start-Process -FilePath $setupAscii `
        -ArgumentList @("--self-test", ('"' + $installerTest + '"')) `
        -PassThru -Wait
    if ($installerProcess.ExitCode -ne 0) {
        throw "安装程序内嵌载荷自检失败：$installerTest"
    }
}
finally {
    if (Test-Path -LiteralPath $installerTest) {
        Remove-Item -LiteralPath $installerTest -Recurse -Force
    }
}
Copy-Item -LiteralPath $setupAscii -Destination (Join-Path $releaseRoot "头控鼠标-安装程序.exe") -Force

Get-Item -LiteralPath $portableZip, (Join-Path $releaseRoot "头控鼠标-安装程序.exe") |
    Select-Object FullName, Length, LastWriteTime
