param(
  [Parameter(Mandatory=$true)][ValidateSet('Prepare','Restore','PrepareRemoval')][string]$Mode,
  [Parameter(Mandatory=$true)][string]$StateFile,
  [string]$PackageManifest,
  [string]$RegistryKey,
  [string]$UninstallRegistryKey,
  [string]$InstallDirectory,
  [switch]$CleanupAfterRestore,
  # Explicit roots are used by isolated installer regression fixtures.
  [string[]]$PreviousDirectories
)
$ErrorActionPreference = 'Stop'
$manifestName = '.canvasflow-install-files.json'

function FullPath([string]$Value) {
  $full = [IO.Path]::GetFullPath($Value)
  if ($full -eq [IO.Path]::GetPathRoot($full)) { return $full }
  return $full.TrimEnd('\','/')
}
function Inside([string]$Root, [string]$Target) {
  $Target.Equals($Root,[StringComparison]::OrdinalIgnoreCase) -or $Target.StartsWith($Root + '\',[StringComparison]::OrdinalIgnoreCase)
}
function IOPath([string]$Value) {
  # Windows PowerShell 5.1 providers still impose MAX_PATH on Copy-Item.
  # Keep logical paths for boundary checks; use extended paths only for I/O.
  $full = FullPath $Value
  if ($full.StartsWith('\\')) { return '\\?\UNC\' + $full.Substring(2) }
  return '\\?\' + $full
}
function SafeRelative([string]$Value) {
  if (-not $Value -or $Value -match '[\x00-\x1f:*?"<>|]' -or [IO.Path]::IsPathRooted($Value)) { return $false }
  foreach ($part in ($Value -split '[/\\]')) { if (-not $part -or $part -eq '.' -or $part -eq '..') { return $false } }
  return $true
}
function CheckedFile([string]$Root,[string]$Relative) {
  if (-not (SafeRelative $Relative)) { throw 'Unsafe relative path in installation state' }
  $target = FullPath (Join-Path $Root $Relative)
  if (-not (Inside $Root $target)) { throw 'Installation state escapes its root' }
  $current = $target
  while (Inside $Root $current) {
    try { $attributes = [IO.File]::GetAttributes((IOPath $current)) }
    catch [IO.FileNotFoundException] { $attributes = 0 }
    catch [IO.DirectoryNotFoundException] { $attributes = 0 }
    if ($attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Filesystem links are not supported during upgrade: $current" }
    if ($current.Equals($Root,[StringComparison]::OrdinalIgnoreCase)) { break }
    $current = Split-Path -Parent $current
  }
  return $target
}
function ReadManifest([string]$File) {
  $value = [IO.File]::ReadAllText((IOPath $File)) | ConvertFrom-Json
  if ($value.version -ne 1 -or $null -eq $value.files) { throw 'Invalid installation file manifest' }
  $set = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
  foreach ($name in $value.files) {
    if (-not (SafeRelative $name)) { throw 'Unsafe path in installation file manifest' }
    [void]$set.Add(($name -replace '/','\'))
  }
  return ,$set
}
function FileHash([string]$File) {
  $stream = [IO.File]::OpenRead((IOPath $File))
  $sha = [Security.Cryptography.SHA256]::Create()
  try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','') }
  finally { $stream.Dispose(); $sha.Dispose() }
}
function WriteJson([string]$File,$Value) {
  [IO.File]::WriteAllText((IOPath $File),($Value | ConvertTo-Json -Depth 12),[Text.UTF8Encoding]::new($false))
}
# Only the installer that prepared this snapshot can release it. A recovery
# directory from an earlier installation is never discovered by name or age.
function RemoveRestoredBackup($Record, [string]$DestinationRoot) {
  $sourceRoot = FullPath $Record.source
  $backup = FullPath $Record.backup
  $pattern = '^' + [regex]::Escape($sourceRoot) + '\.CanvasFlow-upgrade-backup-[0-9a-f]{32}$'
  if ($backup -notmatch $pattern -or (Inside $backup $DestinationRoot) -or (Inside $DestinationRoot $backup)) {
    throw 'Unexpected upgrade backup location'
  }
  $marker = CheckedFile $backup 'CanvasFlow-recovery.json'
  if (-not $Record.recoveryManifestHash -or (FileHash $marker) -ne $Record.recoveryManifestHash) {
    throw 'Recovery manifest could not be verified'
  }
  $files = [Collections.Generic.List[string]]::new()
  $directories = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
  $expected = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
  [void]$expected.Add($marker)
  [void]$directories.Add($backup)
  foreach ($entry in $Record.files) {
    $file = CheckedFile $backup ('files\' + $entry.path)
    if ((FileHash $file) -ne $entry.sha256) { throw 'Recovery file has changed' }
    $files.Add($file)
    [void]$expected.Add($file)
    $parent = Split-Path -Parent $file
    while ($directories.Add($parent)) {
      [void]$expected.Add($parent)
      $parent = Split-Path -Parent $parent
    }
  }
  # An unexpected entry may belong to the user. Leave the whole copy intact.
  foreach ($directory in $directories) {
    foreach ($child in [IO.Directory]::EnumerateFileSystemEntries((IOPath $directory))) {
      if (-not $expected.Contains((Join-Path $directory ([IO.Path]::GetFileName($child))))) {
        throw 'Recovery directory contains additional files or folders'
      }
    }
  }
  foreach ($file in $files) {
    $verified = CheckedFile $backup $file.Substring($backup.Length + 1)
    [IO.File]::Delete((IOPath $verified))
  }
  foreach ($directory in ($directories | Sort-Object Length -Descending)) {
    if ($directory -ne $backup) { [IO.Directory]::Delete((IOPath $directory),$false) }
  }
  [IO.File]::Delete((IOPath $marker))
  [IO.Directory]::Delete((IOPath $backup),$false)
}

function InstalledRoots {
  $roots = @($PreviousDirectories)
  # NSIS is a 32-bit process but electron-builder uses the 64-bit registry view.
  # Read both explicitly, including the uninstaller fallback used by old packages.
  foreach ($hive in @([Microsoft.Win32.RegistryHive]::CurrentUser,[Microsoft.Win32.RegistryHive]::LocalMachine)) {
    foreach ($view in @([Microsoft.Win32.RegistryView]::Registry64,[Microsoft.Win32.RegistryView]::Registry32)) {
      $base = [Microsoft.Win32.RegistryKey]::OpenBaseKey($hive,$view)
      try {
        foreach ($name in @($RegistryKey,$UninstallRegistryKey)) {
          if (-not $name) { continue }
          $key = $base.OpenSubKey($name)
          if (-not $key) { continue }
          try {
            $root = $key.GetValue('InstallLocation')
            $uninstall = $key.GetValue('UninstallString')
            if (-not $root -and $uninstall -match '^"([^"]+)"') { $root = Split-Path -Parent $Matches[1] }
            if ($root) { $roots += $root }
          } finally { $key.Dispose() }
        }
      } finally { $base.Dispose() }
    }
  }
  return @($roots | Where-Object { $_ } | ForEach-Object { FullPath $_ } | Select-Object -Unique)
}
function ProtectedPaths([string]$Root) {
  $configPath = Join-Path $Root 'desktop-config.json'
  $protected = @($configPath)
  if (Test-Path -LiteralPath $configPath) {
    [void](CheckedFile $Root 'desktop-config.json')
    $config = [IO.File]::ReadAllText((IOPath $configPath)) | ConvertFrom-Json
    foreach ($field in @('dataDirectory','backendDirectory')) {
      if (-not $config.$field) { continue }
      if ($config.$field -isnot [string]) { throw "Invalid configured path: $field" }
      $candidate = if ([IO.Path]::IsPathRooted($config.$field)) { FullPath $config.$field } else { FullPath (Join-Path $Root $config.$field) }
      if (Inside $Root $candidate) { $protected += $candidate }
    }
  }
  return $protected
}

if ($Mode -eq 'PrepareRemoval') {
  $root = FullPath $InstallDirectory
  $protected = @(ProtectedPaths $root)
  $lines = @('[Paths]','all=0',('count=' + $protected.Count))
  $index = 0
  foreach ($protectedPath in $protected) {
    $index++
    if ($protectedPath.Equals($root,[StringComparison]::OrdinalIgnoreCase)) { $lines[1] = 'all=1'; continue }
    $relative = $protectedPath.Substring($root.Length+1)
    if (-not (SafeRelative $relative)) { throw 'Unsafe protected data path' }
    $lines += 'path' + $index + '=' + $relative
  }
  # The Unicode NSIS ReadINIStr API expects a UTF-16 INI file.
  [IO.File]::WriteAllLines((IOPath $StateFile),$lines,[Text.Encoding]::Unicode)
  exit 0
}

if ($Mode -eq 'Prepare') {
  if (Test-Path -LiteralPath $StateFile) { throw 'Upgrade preservation was already prepared; do not overwrite its recovery state' }
  $packageFiles = ReadManifest $PackageManifest
  $records = @()
  foreach ($root in (InstalledRoots)) {
    if (-not (Test-Path -LiteralPath (Join-Path $root 'CanvasFlow.exe'))) { continue }
    if ($root -eq [IO.Path]::GetPathRoot($root) -or -not (Test-Path -LiteralPath (Join-Path $root 'resources\app.asar'))) { throw 'Previous installation directory is not a CanvasFlow application' }
    [void](CheckedFile $root 'CanvasFlow.exe')
    # The legacy uninstaller recursively traverses its directory. Fail before invoking
    # it if a junction could lead to data outside the application directory.
    $files = @()
    $pending = [Collections.Generic.Stack[string]]::new(); $pending.Push($root)
    while ($pending.Count) {
      $directory = $pending.Pop()
      foreach ($entry in [IO.Directory]::EnumerateFileSystemEntries((IOPath $directory))) {
        $name = Join-Path $directory ([IO.Path]::GetFileName($entry))
        $attributes = [IO.File]::GetAttributes($entry)
        if ($attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Remove the filesystem link before upgrading: $name" }
        if ($attributes -band [IO.FileAttributes]::Directory) { $pending.Push($name) } else { $files += [pscustomobject]@{FullName=$name} }
      }
    }
    $owned = $packageFiles
    $oldManifest = Join-Path $root $manifestName
    if (Test-Path -LiteralPath $oldManifest) { $owned = ReadManifest $oldManifest }
    $protected = @(ProtectedPaths $root)
    $custom = @($files | Where-Object {
      $file = $_
      -not $owned.Contains($file.FullName.Substring($root.Length+1)) -or @($protected | Where-Object { Inside $_ $file.FullName }).Count -gt 0
    })
    # Configurations may place local data under any installation subdirectory.
    # Keep every non-package file, including config, without interpreting secrets.
    if (-not $custom.Count) { continue }
    $active = @(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and (Inside $root $_.ExecutablePath) })
    if ($active.Count) { throw 'Close CanvasFlow and its local services before upgrading' }
    $backup = $root + '.CanvasFlow-upgrade-backup-' + [Guid]::NewGuid().ToString('N')
    if (Inside $root (FullPath $backup)) { throw 'Upgrade backup must be outside the installation' }
    New-Item -ItemType Directory -Path $backup -ErrorAction Stop | Out-Null
    $backupFiles = Join-Path $backup 'files'
    New-Item -ItemType Directory -Path $backupFiles -ErrorAction Stop | Out-Null
    $saved = @()
    foreach ($file in $custom) {
      $relative = $file.FullName.Substring($root.Length+1)
      $source = CheckedFile $root $relative
      $destination = CheckedFile $backupFiles $relative
      [IO.Directory]::CreateDirectory((IOPath (Split-Path -Parent $destination))) | Out-Null
      $before = FileHash $source
      [IO.File]::Copy((IOPath $source),(IOPath $destination),$false)
      if ((FileHash $destination) -ne $before -or (FileHash $source) -ne $before) { throw 'Data changed or copy verification failed; upgrade stopped' }
      $saved += @{path=$relative;sha256=$before}
    }
    $record = @{source=$root;backup=$backup;files=$saved}
    $recoveryManifest = Join-Path $backup 'CanvasFlow-recovery.json'
    WriteJson $recoveryManifest $record
    $record.recoveryManifestHash = FileHash $recoveryManifest
    $records += $record
  }
  WriteJson $StateFile @{version=1;installations=$records}
  Write-Output ('Verified preserved installation data: ' + $records.Count)
  exit 0
}

$state = [IO.File]::ReadAllText((IOPath $StateFile)) | ConvertFrom-Json
if ($state.version -ne 1) { throw 'Invalid upgrade state' }
$destinationRoot = FullPath $InstallDirectory
if (-not (Test-Path -LiteralPath (Join-Path $destinationRoot 'CanvasFlow.exe'))) { throw 'The new application has not been installed' }
foreach ($record in $state.installations) {
  $backup = FullPath $record.backup
  $sourceRoot = FullPath $record.source
  foreach ($file in $record.files) {
    $source = CheckedFile $backup ('files\' + $file.path)
    $destination = CheckedFile $destinationRoot $file.path
    if ((FileHash $source) -ne $file.sha256) { throw 'Upgrade recovery data failed verification' }
    if ([IO.File]::Exists((IOPath $destination))) {
      if ((FileHash $destination) -eq $file.sha256) { continue }
      throw "Refusing to overwrite a different file; recovery copy retained in $backup"
    }
    [IO.Directory]::CreateDirectory((IOPath (Split-Path -Parent $destination))) | Out-Null
    [IO.File]::Copy((IOPath $source),(IOPath $destination),$false)
    if ((FileHash $destination) -ne $file.sha256) { throw 'Restored installation data failed verification' }
  }
  # Preserve relative settings. Absolute internal paths must follow a changed install location.
  $configFile = Join-Path $destinationRoot 'desktop-config.json'
  if (-not $sourceRoot.Equals($destinationRoot,[StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $configFile)) {
    $config = [IO.File]::ReadAllText((IOPath $configFile)) | ConvertFrom-Json
    foreach ($field in @('dataDirectory','backendDirectory')) {
      if ($config.$field -and [IO.Path]::IsPathRooted($config.$field)) {
        $original = FullPath $config.$field
        if (Inside $sourceRoot $original) {
          $config.$field = if ($original.Equals($sourceRoot,[StringComparison]::OrdinalIgnoreCase)) { $destinationRoot } else { Join-Path $destinationRoot $original.Substring($sourceRoot.Length+1) }
        }
      }
    }
    WriteJson $configFile $config
  }
}
Write-Output 'Preserved data restored.'
if ($CleanupAfterRestore) {
  # Wait for every recorded installation, including config path migration.
  foreach ($record in $state.installations) {
    try { RemoveRestoredBackup $record $destinationRoot }
    catch { Write-Warning "Data was restored. Could not clean up $($record.backup): $($_.Exception.Message)" }
  }
}
