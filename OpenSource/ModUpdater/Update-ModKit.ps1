# Copyright (c) 2026-2027 Callback LLP
# SPDX-License-Identifier: MIT
[CmdletBinding()]
param(
    [string]$Directory,
    [ValidateSet('BlueprintBinary', 'NativeSdk')][string]$Kind,
    [string]$Channel,
    [string]$Tag,
    [string]$InstalledTag,
    [string]$CookingBase,
    [switch]$AllCookingBases,
    [string]$CookingBaseArchive,
    [switch]$ListCookingBases,
    [string]$EngineRoot,
    [string]$PythonPath,
    [switch]$Check,
    [switch]$Rollback,
    [switch]$Recover
)
$ErrorActionPreference = 'Stop'
if (-not $Directory) {
    $Directory = if ((Test-Path -LiteralPath (Join-Path $PSScriptRoot 'Config/ModKitReleaseManifest.json')) -or
                     (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.modkit-update/state.json'))) {
        $PSScriptRoot
    } else { Join-Path $PSScriptRoot 'KLETKA_ModKit' }
}
if (-not $PythonPath -and -not $EngineRoot) {
    $key = Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\EpicGames\Unreal Engine\5.8' -ErrorAction SilentlyContinue
    if ($key) { $EngineRoot = $key.InstalledDirectory }
}
if (-not $PythonPath -and $EngineRoot) {
    $PythonPath = Join-Path $EngineRoot 'Engine\Binaries\ThirdParty\Python3\Win64\python.exe'
}
if (-not $PythonPath) {
    $command = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($command -and $command.Source -notlike '*WindowsApps*') { $PythonPath = $command.Source }
}
if (-not $PythonPath -or -not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    throw 'Pass -EngineRoot pointing to your UE 5.8 folder, or -PythonPath pointing to Python 3.11+.'
}
& $PythonPath -c 'import sys; assert sys.version_info >= (3,11), "Python 3.11+ required"'
if ($LASTEXITCODE -ne 0) { throw 'Unsupported Python runtime.' }
$arguments = @('-X', 'utf8', (Join-Path $PSScriptRoot 'modkit_update.py'),
    '--directory', $Directory)
if ($Kind) { $arguments += @('--kind', $Kind) }
if ($Channel) { $arguments += @('--channel', $Channel) }
if ($Tag) { $arguments += @('--tag', $Tag) }
if ($Check) { $arguments += '--check' }
if ($InstalledTag) { $arguments += @('--installed-tag', $InstalledTag) }
if ($CookingBase) { $arguments += @('--cooking-base', $CookingBase) }
if ($AllCookingBases) { $arguments += '--all-cooking-bases' }
if ($ListCookingBases) { $arguments += '--list-cooking-bases' }
if ($CookingBaseArchive) { $arguments += @('--cooking-base-archive', $CookingBaseArchive) }
if ($Rollback) { $arguments += '--rollback' }
if ($Recover) { $arguments += '--recover' }
& $PythonPath @arguments
if ($LASTEXITCODE -ne 0) { throw 'ModKit update stopped. Read the conflict/error above; do not delete your mods.' }
