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

# A link or junction is removed as a link; nothing is ever removed through one.
# (Remove-Item -Recurse of Windows PowerShell 5.1 can follow a junction into what it points to.)
function Test-Link($path) {
    $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    return [bool]($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))
}
function Remove-Tree($path) {
    $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    if (-not $item) { return }
    if (-not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        if ($item.PSIsContainer) {
            foreach ($child in @(Get-ChildItem -LiteralPath $path -Force)) { Remove-Tree $child.FullName }
        }
        $item.Attributes = "Normal"
    }
    $item.Delete()
}

# The names are those of updater.py (tools/installer-tests compares them).
$note = Join-Path $InstallDir "update\switch.json"
$updater = Join-Path $InstallDir "update\run\updater.py"
$prefix = Join-Path $InstallDir "tools\brkraw"
$aside = "$prefix.before-install"  # the environment of an update, until the new one is installed
$mark = "$prefix.installing"  # says that $aside is that environment; without it $aside is rubbish
$restore = $false  # true from the moment $aside matters until the new environment is installed
# A tools folder that is a link was put elsewhere by someone: nothing is moved or removed below it.
$linked = Test-Link (Join-Path $InstallDir "tools")

function Test-Unfinished {
    if (Test-Path -LiteralPath $note) { return $true }
    return ((-not (Test-Path -LiteralPath $prefix)) -and (Test-Path -LiteralPath "$prefix.old" -PathType Container) -and
            (-not (Test-Link "$prefix.old")))
}

# An environment that "uv tool" did not make (an update made it).
function Test-ToSetAside {
    return ((Test-Link $prefix) -or ((Test-Path -LiteralPath $prefix) -and
            (-not (Test-Path -LiteralPath (Join-Path $prefix "uv-receipt.toml")))))
}

# Puts an update from inside the viewer that was not finished right, with updater.py on the base Python.
function Repair-Update {
    if ((Test-Link (Join-Path $InstallDir "tools")) -or (Test-Link (Join-Path $InstallDir "update"))) { return }
    if (-not (Test-Unfinished)) { return }
    if (-not (Test-Path -LiteralPath $updater)) { Log "the repair cannot be run: no $updater"; return }
    $ErrorActionPreference = "Continue"  # local to this function; native programs are judged by exit code
    $py = $null
    foreach ($dir in @(Get-ChildItem (Join-Path $InstallDir "python") -Directory -ErrorAction SilentlyContinue)) {
        $candidate = Join-Path $dir.FullName "python.exe"
        if (Test-Path -LiteralPath $candidate) {
            & $candidate -I -c "pass" 2>&1 | Out-Null
            if ($LASTEXITCODE -eq 0) { $py = $candidate; break }
        }
    }
    if (-not $py) { Log "the repair cannot be run: no base Python"; return }
    # The repair puts the earlier uv.exe back; the one this installer brought stays.
    $uvExe = Join-Path $InstallDir "uv.exe"
    Copy-Item -LiteralPath $uvExe -Destination "$uvExe.bundled" -Force -ErrorAction Stop
    try {
        Log "STEP repair"
        & $py -I $updater repair $InstallDir 2>&1 | ForEach-Object { Log ([string]$_) }
    }
    finally {
        Move-Item -LiteralPath "$uvExe.bundled" -Destination $uvExe -Force
    }
    if (Test-Unfinished) { throw "an update of BrkRaw is running or could not be put right yet; close BrkRaw and try again" }
}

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

    Repair-Update

    Run-Step "python" @("python", "install", "3.12")

    $wheels = Join-Path $InstallDir "wheels"
    # By version: the folder may still hold the wheels of an earlier version.
    $viewerWhl = Get-ChildItem $wheels -Filter "brkraw_viewer-$ViewerVersion-cp310-abi3-win_amd64.whl" | Select-Object -First 1
    $brkrawWhl = Get-ChildItem $wheels -Filter "brkraw-$BrkrawVersion-py3-none-any.whl" | Select-Object -First 1
    if (-not $viewerWhl) { throw "bundled brkraw_viewer $ViewerVersion wheel not found in $wheels" }
    if (-not $brkrawWhl) { throw "bundled brkraw $BrkrawVersion wheel not found in $wheels" }
    # Dependencies come from the default index (PyPI) only.
    $toolArgs = @("tool", "install", $brkrawWhl.FullName, "--with", $viewerWhl.FullName, "--python", "3.12", "--force")
    # An environment that "uv tool" did not make (an update made it) is set aside, and comes back when this fails.
    $restore = -not $linked
    if ($linked) {
        Log "the tools folder is a link; the older environment was not set aside"
    }
    elseif ((Test-Path -LiteralPath $mark) -and (Test-Path -LiteralPath $aside)) {
        Remove-Tree $prefix  # an installation was stopped: its half made environment goes
    }
    else {
        Remove-Tree $mark
        if (Test-Path -LiteralPath $aside) {
            try { Remove-Tree $aside }
            catch {
                if (Test-ToSetAside) { throw ("could not remove " + $aside + "; nothing was installed: " + $_.Exception.Message) }
                Log ("could not remove " + $aside + ": " + $_.Exception.Message)
            }
        }
        if (Test-ToSetAside) {
            Set-Content -LiteralPath $mark -Value "set aside" -Encoding ASCII
            [IO.Directory]::Move($prefix, $aside)
        }
    }
    Run-Step "packages" $toolArgs

    $bin = Join-Path $InstallDir "bin"
    if (-not (Test-Path (Join-Path $bin "brkraw.exe"))) { throw "brkraw.exe not found in $bin after install" }
    # First of all the mark goes: from here on the environment that was set aside is not put back.
    if (-not $linked) { Remove-Tree $mark }
    $restore = $false

    # Installed: nothing of an earlier update may bring an earlier version back. The note goes first.
    # Nothing is removed through a folder that is a link.
    if (-not (Test-Link (Join-Path $InstallDir "update"))) { Remove-Tree $note }
    $left = @("uv.old", "uv.exe.old", "uv.exe.old.part" | ForEach-Object { Join-Path $InstallDir $_ })
    if (-not $linked) { $left += @("$prefix.old", "$prefix.next", $aside) }
    foreach ($path in $left) {
        try { Remove-Tree $path }
        catch { Log ("could not remove " + $path + ": " + $_.Exception.Message) }
    }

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
    if ($restore -and (Test-Path -LiteralPath $mark) -and (Test-Path -LiteralPath $aside)) {
        try {
            Remove-Tree $prefix
            [IO.Directory]::Move($aside, $prefix)
            Remove-Tree $mark
        }
        catch { Log ("could not put the earlier environment back: " + $_.Exception.Message) }
    }
    Write-Error $_.Exception.Message
    exit 1
}
