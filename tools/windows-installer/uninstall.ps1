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
# Files that remain after Inno removes its own files (python, tools, bin, log), and what updates from
# inside the viewer made (update, cache, the earlier uv; *.old and *.next are in tools).
foreach ($d in @("tools", "python", "bin", "update", "cache", "uv.exe", "uv.old", "uv.exe.old", "uv.exe.old.part")) {
    try { Remove-Tree (Join-Path $InstallDir $d) }
    catch { Write-Warning $_.Exception.Message }
}
exit 0
