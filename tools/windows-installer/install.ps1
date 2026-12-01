# Steps run by the BrkRaw installer wizard. PowerShell 5.1 compatible, no external modules.
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [Parameter(Mandatory = $true)][string]$ViewerVersion,
    [Parameter(Mandatory = $true)][string]$BrkrawVersion,
    [string]$Prerelease = "false",
    [string]$AddToPath = "false"
)
$ErrorActionPreference = "Stop"
$log = Join-Path $InstallDir "install.log"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
function Log($msg) { "{0} {1}" -f (Get-Date -Format s), $msg | Add-Content -Path $log -Encoding UTF8 }

try {
    $uv = Join-Path $InstallDir "uv.exe"
    if (-not (Test-Path $uv)) { throw "bundled uv.exe not found at $uv" }
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $InstallDir "python"
    $env:UV_TOOL_DIR = Join-Path $InstallDir "tools"
    $env:UV_TOOL_BIN_DIR = Join-Path $InstallDir "bin"
    $env:UV_NO_PROGRESS = "1"

    function Run-Step($title, $uvArgs) {
        Log ("STEP " + $title + ": uv " + ($uvArgs -join " "))
        $out = & $uv @uvArgs 2>&1 | Out-String
        Log $out
        if ($LASTEXITCODE -ne 0) { throw ("step failed ($title), exit code $LASTEXITCODE") }
    }

    Run-Step "python" @("python", "install", "3.12")

    $toolArgs = @("tool", "install", "brkraw-viewer==$ViewerVersion", "--with", "brkraw==$BrkrawVersion", "--python", "3.12")
    if ($Prerelease -eq "true") {
        $toolArgs += @("--index-url", "https://test.pypi.org/simple/",
                       "--extra-index-url", "https://pypi.org/simple/",
                       "--index-strategy", "unsafe-best-match", "--prerelease", "allow")
    }
    Run-Step "packages" $toolArgs

    $bin = Join-Path $InstallDir "bin"
    if (-not (Test-Path (Join-Path $bin "brkraw.exe"))) { throw "brkraw.exe not found in $bin after install" }

    if ($AddToPath -eq "true") {
        $cur = [Environment]::GetEnvironmentVariable("Path", "User")
        if ($null -eq $cur) { $cur = "" }
        $parts = $cur -split ";" | Where-Object { $_ -ne "" }
        if ($parts -notcontains $bin) {
            [Environment]::SetEnvironmentVariable("Path", (($parts + $bin) -join ";"), "User")
            Log "added $bin to user PATH"
        }
    }
    Log "install finished"
    exit 0
}
catch {
    Log ("ERROR: " + $_.Exception.Message)
    Write-Error $_.Exception.Message
    exit 1
}
