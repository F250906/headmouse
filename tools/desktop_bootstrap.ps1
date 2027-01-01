param(
    [switch]$Control
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
$pythonw = Join-Path $projectRoot ".venv\Scripts\pythonw.exe"
$launcher = if ($Control) {
    Join-Path $PSScriptRoot "desktop_main.pyw"
}
else {
    Join-Path $PSScriptRoot "desktop_head_demo.pyw"
}
$icacls = Join-Path $env:SystemRoot "System32\icacls.exe"

function Show-Error([string]$message) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show(
        $message,
        "头控鼠标",
        [System.Windows.Forms.MessageBoxButtons]::OK,
        [System.Windows.Forms.MessageBoxIcon]::Error
    ) | Out-Null
}

try {
    foreach ($executable in @($python, $pythonw)) {
        if (-not (Test-Path -LiteralPath $executable)) {
            throw "Python executable not found: $executable"
        }
        & $icacls $executable /setintegritylevel M | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "Could not set Medium integrity on: $executable"
        }
    }

    if (-not (Test-Path -LiteralPath $launcher)) {
        throw "Desktop launcher not found: $launcher"
    }

$launchArgs = @("`"$launcher`"")
    Start-Process -FilePath $pythonw -ArgumentList $launchArgs -WorkingDirectory $projectRoot
}
catch {
    Show-Error($_.Exception.Message)
    exit 1
}
