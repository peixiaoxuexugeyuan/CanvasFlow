# Run in a fresh, dedicated Windows x64 VM under one test account. No downloads.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$PreviousInstaller,
    [Parameter(Mandatory)][string]$CandidateInstaller,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$CandidateSha256,
    [Parameter(Mandatory)][string]$WorkDir
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($env:OS -ne 'Windows_NT' -or ![Environment]::Is64BitProcess) { throw 'A 64-bit Windows process is required.' }

function Find-CanvasFlowRegistration {
    $keys = @(
        'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
        'HKCU:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
        'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
        'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*'
    )
    foreach ($key in $keys) {
        Get-Item -Path $key -ErrorAction SilentlyContinue | Where-Object {
            $_.GetValue('DisplayName', '') -match 'CanvasFlow' -or $_.GetValue('UninstallString', '') -match 'CanvasFlow'
        }
    }
}
function Assert-CleanMachine {
    if (@(Get-Process -Name CanvasFlow,CanvasFlowBackend -ErrorAction SilentlyContinue).Count -gt 0) { throw 'A CanvasFlow process already exists.' }
    if (@(Find-CanvasFlowRegistration).Count -gt 0) { throw 'CanvasFlow is already registered on this machine.' }
    $paths = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\CanvasFlow')
        (Join-Path $env:LOCALAPPDATA 'Programs\canvasflow-desktop')
        (Join-Path $env:LOCALAPPDATA 'canvasflow-desktop-updater')
        (Join-Path $env:APPDATA 'CanvasFlow')
        (Join-Path $env:APPDATA 'canvasflow-desktop')
        (Join-Path $env:ProgramFiles 'CanvasFlow')
        (Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'CanvasFlow.lnk')
    )
    foreach ($p in $paths) {
        if (Test-Path -LiteralPath $p) { throw "Existing CanvasFlow installation or user profile detected at $p." }
    }
}
function Get-Digest([string]$File) {
    (Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Write-Evidence {
    [IO.File]::WriteAllText((Join-Path $work 'acceptance.json'), ($report | ConvertTo-Json -Depth 6))
}
function Record-Step([string]$Name, $Details) {
    $report.steps += [ordered]@{ name = $Name; utc = [DateTime]::UtcNow.ToString('o'); details = $Details }
    Write-Evidence
}
function Check-Build([string]$Version, [long]$BuildNumber) {
    $path = Join-Path $install 'canvasflow-build.json'
    $info = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($info.version -ne $Version -or $info.buildNumber -ne $BuildNumber) { throw "Unexpected installed build, expected $Version ($BuildNumber)." }
}
function Run-Program([string]$File, [string]$Arguments, [int]$Seconds) {
    $p = Start-Process -FilePath $File -ArgumentList $Arguments -WindowStyle Hidden -PassThru
    if (!$p.WaitForExit($Seconds * 1000)) { throw "$([IO.Path]::GetFileName($File)) did not exit after $Seconds seconds." }
    if ($p.ExitCode -ne 0) { throw "$([IO.Path]::GetFileName($File)) exited with $($p.ExitCode)." }
}
function Check-Fixtures {
    foreach ($row in $fixtures.GetEnumerator()) {
        if (!(Test-Path -LiteralPath $row.Key -PathType Leaf) -or (Get-Digest $row.Key) -ne $row.Value) {
            throw "Fixture changed or disappeared: $($row.Key)"
        }
    }
}
function Check-PackageFiles {
    $manifest = Join-Path $install '.canvasflow-install-files.json'
    $list = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($list.version -ne 1 -or $list.files.Count -lt 1) { throw 'Invalid installed-files manifest.' }
    $prefix = $install + '\'
    $missing = [Collections.Generic.List[string]]::new()
    foreach ($file in $list.files) {
        $path = [IO.Path]::GetFullPath((Join-Path $install $file))
        if (!$path.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) { throw "Path outside installation: $file" }
        if (![IO.File]::Exists($path)) { $missing.Add($file) }
    }
    if ($missing.Count) {
        [IO.File]::WriteAllLines((Join-Path $work 'missing-files.txt'), $missing)
        throw "$($missing.Count) files missing after upgrade."
    }
    Record-Step 'Candidate file inventory' @{ count = $list.files.Count; manifestSha256 = Get-Digest $manifest }
}

$work = [IO.Path]::GetFullPath($WorkDir)
if ([IO.Directory]::Exists($work) -or [IO.File]::Exists($work)) { throw 'WorkDir must be a new, unused directory.' }
$old = (Get-Item -LiteralPath $PreviousInstaller -ErrorAction Stop).FullName
$new = (Get-Item -LiteralPath $CandidateInstaller -ErrorAction Stop).FullName
$oldSha = 'd97d8cc9e3890b2fe43e3b4313ca4d581a02d3644931191dac6b2180136dd4f3'
$install = Join-Path $work 'app'
$exe = Join-Path $install 'CanvasFlow.exe'
$report = [ordered]@{ status = 'running'; utc = [DateTime]::UtcNow.ToString('o'); hostOS = [Environment]::OSVersion.VersionString; previousBuild = 2026120602; candidateBuild = 2026121601; steps = @() }
$null = New-Item -ItemType Directory -Path $work
try {
    Assert-CleanMachine
    $oldHash = Get-Digest $old
    $newHash = Get-Digest $new
    if ($oldHash -ne $oldSha -or $newHash -ne $CandidateSha256) { throw 'Installer SHA-256 mismatch.' }
    Record-Step 'Clean preflight and installer identity' @{ previousSha256 = $oldHash; candidateSha256 = $newHash }
    Run-Program $old "/S /D=$install" 900
    Check-Build '1.0.4' 2026120602
    Record-Step 'Installed v1.0.4' @{ exitCode = 0 }

    $data = Join-Path $install 'userdata\data'
    $previousBackup = "$install.CanvasFlow-upgrade-backup-00000000000000000000000000000001"
    $null = New-Item -ItemType Directory -Path $data, $previousBackup
    $samples = @{
        (Join-Path $install 'desktop-config.json') = '{"dataDirectory":"userdata/data"}'
        (Join-Path $data 'fixture.txt') = 'persistent project fixture'
        (Join-Path $install 'resources\custom-fixture.txt') = 'persistent custom file'
        (Join-Path $previousBackup 'fixture.txt') = 'previous recovery copy'
    }
    $fixtures = @{}
    foreach ($entry in $samples.GetEnumerator()) {
        [IO.File]::WriteAllText($entry.Key, $entry.Value)
        $fixtures[$entry.Key] = Get-Digest $entry.Key
    }
    Run-Program $new "/S /D=$install" 900
    Check-Build '1.1.0' 2026121601
    Check-Fixtures
    $backups = @(Get-ChildItem -LiteralPath $work -Directory -Filter 'app.CanvasFlow-upgrade-backup-*')
    if ($backups.Count -ne 1 -or $backups[0].FullName -ne $previousBackup) { throw 'Unexpected upgrade backup directories.' }
    Record-Step 'In-place upgrade preserved fixtures and cleaned its own backup' @{ exitCode = 0; fixtureCount = $fixtures.Count }
    Check-PackageFiles

    Run-Program $exe '--desktop-self-test' 150
    $log = Join-Path $data 'local-logs\desktop.log'
    $content = Get-Content -LiteralPath $log -Raw -Encoding UTF8
    Copy-Item -LiteralPath $log -Destination (Join-Path $work 'desktop-self-test.log')
    if ($content -notmatch 'Desktop self-test: renderer bridge ready' -or $content -notmatch 'final save confirmed') { throw 'Missing renderer or save acknowledgement.' }
    Record-Step 'Desktop startup, renderer bridge and final save' @{ exitCode = 0 }
    $uninstaller = Join-Path $install 'Uninstall CanvasFlow.exe'
    Run-Program $uninstaller '/S' 300
    $deadline = [DateTime]::UtcNow.AddMinutes(3)
    do {
        $installed = (Test-Path -LiteralPath $exe) -or (Test-Path -LiteralPath (Join-Path $install 'resources\app.asar')) -or (@(Find-CanvasFlowRegistration).Count -gt 0)
        if (!$installed) { break }
        Start-Sleep -Seconds 1
    } while ([DateTime]::UtcNow -lt $deadline)
    if ($installed) { throw 'Uninstall did not remove the application or its registration.' }
    Check-Fixtures
    Record-Step 'Uninstall removed product and preserved user files' @{ exitCode = 0; fixtureCount = $fixtures.Count }
    $report.status = 'passed'
    Write-Evidence
} catch {
    $report.status = 'failed'
    $report.error = $_.Exception.Message
    Write-Evidence
    throw
}
