# Removes the BrkRaw install directory and its user PATH entry.
# Never touches data folders or ~/.brkraw.
param([Parameter(Mandatory = $true)][string]$InstallDir)
$ErrorActionPreference = "Continue"
$bin = Join-Path $InstallDir "bin"
$cur = [Environment]::GetEnvironmentVariable("Path", "User")
if ($cur) {
    $kept = $cur -split ";" | Where-Object { $_ -ne "" -and $_ -ne $bin }
    [Environment]::SetEnvironmentVariable("Path", ($kept -join ";"), "User")
}
# Files that remain after Inno removes its own files (python, tools, bin, log).
foreach ($d in @("tools", "python", "bin")) {
    $p = Join-Path $InstallDir $d
    if (Test-Path $p) { Remove-Item -LiteralPath $p -Recurse -Force -ErrorAction SilentlyContinue }
}
exit 0
