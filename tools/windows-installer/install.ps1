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
        # Windows PowerShell 5.1 turns native stderr lines into ErrorRecords; "Stop" would abort on
        # uv's normal progress output. Relax it for the native call only and judge by exit code.
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            & $uv @uvArgs 2>&1 | ForEach-Object { Log ([string]$_) }
            $code = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $prevEap
        }
        if ($code -ne 0) { throw ("step failed ($title), exit code $code") }
    }

    Run-Step "python" @("python", "install", "3.12")

    $wheels = Join-Path $InstallDir "wheels"
    $viewerWhl = Get-ChildItem $wheels -Filter "brkraw_viewer-*.whl" | Select-Object -First 1
    $brkrawWhl = Get-ChildItem $wheels -Filter "brkraw-*.whl" | Select-Object -First 1
    $accelWhl = Get-ChildItem $wheels -Filter "brkraw_viewer_accel-*.whl" | Select-Object -First 1
    if (-not $accelWhl) { throw "bundled brkraw_viewer_accel wheel not found in $wheels" }
    if (-not $viewerWhl) { throw "bundled brkraw_viewer wheel not found in $wheels" }
    if (-not $brkrawWhl) { throw "bundled brkraw wheel not found in $wheels" }
    # Dependencies come from the default index (PyPI) only.
    $toolArgs = @("tool", "install", $brkrawWhl.FullName, "--with", $viewerWhl.FullName, "--with", $accelWhl.FullName, "--python", "3.12", "--force")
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
