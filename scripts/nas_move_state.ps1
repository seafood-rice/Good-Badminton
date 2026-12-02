<#
.SYNOPSIS
Move Kestrel's videos/, outputs/ and data/ from the checkout to the NAS lake, leaving junctions.

.DESCRIPTION
Dry run by default: prints what it would do. With -Execute, for each root it copies with
robocopy, verifies file count, byte total and a SHA-256 sample, renames the original folder to
<name>.ssd-backup-<stamp> and creates a junction <name> -> <Lake>\<name>. Nothing is deleted.
A manifest is written to <Lake>\_migration\<stamp>.json AND <Checkout>\.nas-move\<stamp>.json,
so -Rollback still works when the NAS is unreachable.
-Rollback -Stamp <stamp> -Execute puts the backups back (the lake copy is kept; only the
junction itself is removed). If the lake gained new or changed files since the move, rollback
refuses unless -Force. Rollback moves the junction aside before restoring the backup and puts it
back if that fails, so a failed rollback never leaves you with only a backup.
-IgnoreRunning skips the "Kestrel is running" check (port, container, python processes).
-Force overrides data-safety refusals only: rollback with new/changed lake files, and source
roots that contain junctions/symlinks (which robocopy /XJ would not copy). The two are independent.
Runbook: docs/runbooks/nas-storage.md.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Lake,
    [string]$Checkout = (Split-Path -Parent $PSScriptRoot),
    [ValidatePattern('^[A-Za-z0-9_,-]+$')][string[]]$Names = @('videos', 'outputs', 'data'),
    [switch]$Execute,
    [switch]$Rollback,
    [string]$Stamp,
    [switch]$Force,
    [switch]$IgnoreRunning,
    [int]$SampleSize = 50,
    [int]$Port = 5050
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false   # robocopy exits 1-7 on success
# -File passes 'a,b' as one string: split on commas, drop duplicates (case-insensitive, order kept)
$seen = @{}
$Names = @($Names | ForEach-Object { $_ -split ',' } | Where-Object { $_ } | Where-Object {
    $k = $_.ToLowerInvariant(); if ($seen.ContainsKey($k)) { $false } else { $seen[$k] = $true; $true } })

# Long, absolute form of a path (expands 8.3 names such as C:\Users\SEAFOO~1).
function Resolve-Long([string]$Path) {
    $full = (Get-Item -LiteralPath $Path -Force).FullName
    return [IO.Path]::GetFullPath($full).TrimEnd('\')
}
function Norm([string]$Path) { return ([IO.Path]::GetFullPath($Path)).TrimEnd('\') }
function Test-Inside([string]$Child, [string]$Parent) {
    $c = (Norm $Child) + '\'; $p = (Norm $Parent) + '\'
    return $c.StartsWith($p, [StringComparison]::OrdinalIgnoreCase)
}

$Checkout = Resolve-Long $Checkout
if ($Rollback) {
    # The NAS may be down during a rollback; the manifest is also kept in the checkout.
    $Lake = if (Test-Path -LiteralPath $Lake -PathType Container) { Resolve-Long $Lake } else { Norm $Lake }
} else {
    if (-not (Test-Path -LiteralPath $Lake -PathType Container)) { throw "Lake folder not found: $Lake (is the NAS drive connected?)" }
    $Lake = Resolve-Long $Lake
}
if ((Test-Inside $Lake $Checkout) -or (Test-Inside $Checkout $Lake)) { throw "Lake ($Lake) and checkout ($Checkout) must not contain one another." }
$MigDir = [IO.Path]::Combine($Lake, '_migration')   # not Join-Path: it needs the drive to exist
$LocalMigDir = Join-Path $Checkout '.nas-move'
$mode = if ($Execute) { 'EXECUTE' } else { 'DRY RUN' }
Write-Host "[$mode] checkout=$Checkout lake=$Lake"

# A junction or symlink. Other reparse points are ordinary folders/files for this script: folders
# moved out of OneDrive keep a cloud-files tag (0x9000x01A) with their data local, and robocopy
# /XJ copies them.
function Test-LinkItem($Item) {
    return ($null -ne $Item) -and ($Item.LinkType -in @('Junction', 'SymbolicLink'))
}
function Test-IsLink([string]$Path) {
    return Test-LinkItem (Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue)
}

function Get-LinkTarget([string]$Path) {
    $t = @((Get-Item -LiteralPath $Path -Force).Target)
    if (-not $t.Count) { return $null }
    return (Norm ($t[0] -replace '^\\\?\?\\', ''))
}

function Get-Tree([string]$Path) {
    $files = @(Get-ChildItem -LiteralPath $Path -Recurse -File -Force)
    $bytes = [int64]0
    $newest = [int64]0
    foreach ($f in $files) {
        $bytes += $f.Length
        if ($f.LastWriteTimeUtc.Ticks -gt $newest) { $newest = $f.LastWriteTimeUtc.Ticks }
    }
    [pscustomobject]@{ Count = $files.Count; Bytes = $bytes; Newest = $newest; Files = $files }
}

function Assert-Idle {
    if ($IgnoreRunning) { return }
    $busy = @()
    $listening = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
        Where-Object { $_.Port -eq $Port }
    if ($listening) { $busy += "something listens on port $Port" }
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        $running = @(docker ps --format '{{.Names}}' 2>$null)
        if ($running -contains 'kestrel') { $busy += "the 'kestrel' container is running" }
    }
    $procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like 'python*.exe' -or $_.Name -like 'pythonw*.exe' } |
        Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($Checkout, [StringComparison]::OrdinalIgnoreCase) -ge 0 })
    foreach ($pr in $procs) { $busy += "python process $($pr.ProcessId) uses this checkout" }
    if ($busy.Count) { throw "Stop Kestrel first, or pass -IgnoreRunning: $($busy -join '; ')" }
}

$script:manifestTouched = $false
function Write-Manifest {
    if (-not $script:manifestTouched) { return }
    $json = [ordered]@{ stamp = $Stamp; checkout = $Checkout; lake = $Lake; entries = @($script:entries) } |
        ConvertTo-Json -Depth 4
    # The checkout copy is required: it is what -Rollback uses when the NAS is down.
    New-Item -ItemType Directory -Force -Path $LocalMigDir | Out-Null
    Set-Content -LiteralPath ([IO.Path]::Combine($LocalMigDir, "$Stamp.json")) -Value $json -Encoding utf8
    # The lake copy is best effort.
    try {
        New-Item -ItemType Directory -Force -Path $MigDir | Out-Null
        Set-Content -LiteralPath ([IO.Path]::Combine($MigDir, "$Stamp.json")) -Value $json -Encoding utf8
    } catch {
        Write-Warning "could not write the manifest copy on the lake ($MigDir): $($_.Exception.Message)"
    }
}

if ($Rollback) {
    if (-not $Stamp) { throw "-Rollback needs -Stamp (see $LocalMigDir\*.json)" }
    $manifestPath = [IO.Path]::Combine($LocalMigDir, "$Stamp.json")
    if (-not (Test-Path -LiteralPath $manifestPath)) { $manifestPath = [IO.Path]::Combine($MigDir, "$Stamp.json") }
    if (-not (Test-Path -LiteralPath $manifestPath)) { throw "No manifest for stamp $Stamp in $LocalMigDir or $MigDir" }
    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    if ($Execute) { Assert-Idle }

    # Pass 1: check every entry before changing anything.
    $todo = @()
    $problems = @()
    foreach ($e in $manifest.entries) {
        $srcIsLink = Test-IsLink $e.source
        if (-not (Test-Path -LiteralPath $e.backup -PathType Container)) {
            if ((Test-Path -LiteralPath $e.source -PathType Container) -and -not $srcIsLink) {
                Write-Host "rollback $($e.name): already rolled back"
                continue
            }
            $problems += "Backup missing: $($e.backup)"; continue
        }
        if ((Test-Path -LiteralPath $e.source) -and -not $srcIsLink) { $problems += "$($e.source) is a real folder, not the junction; not touching it"; continue }
        if ($srcIsLink) {
            $target = Get-LinkTarget $e.source
            if ($target -ne (Norm $e.lake)) { $problems += "$($e.source) is a junction to '$target', not to '$($e.lake)'; refusing to remove it"; continue }
        }
        try {
            $now = Get-Tree $e.lake
            $changed = @()
            foreach ($f in $now.Files) {
                $rel = [IO.Path]::GetRelativePath($e.lake, $f.FullName)
                $old = Join-Path $e.backup $rel
                if (-not (Test-Path -LiteralPath $old -PathType Leaf)) { $changed += "new: $rel"; continue }
                $o = Get-Item -LiteralPath $old -Force
                if ($o.Length -ne $f.Length -or [Math]::Abs(($o.LastWriteTimeUtc - $f.LastWriteTimeUtc).TotalSeconds) -gt 2) { $changed += "changed: $rel" }
            }
            if ($changed.Count) {
                $shown = ($changed | Select-Object -First 20) -join "`n  "
                $msg = "$($e.lake) has $($changed.Count) new/changed file(s) since the move (first 20):`n  $shown`nCopy them back by hand, or pass -Force to roll back anyway."
                if ($Force) { Write-Warning $msg } else { $problems += $msg; continue }
            }
        } catch {
            if (-not (Test-Path -LiteralPath $e.lake)) {
                Write-Warning "lake unreachable, cannot check for new files ($($e.lake))"
            } else {
                $problems += "Could not scan $($e.lake): $($_.Exception.Message)"; continue
            }
        }
        $todo += $e
    }
    if ($problems.Count) { throw ("Rollback refused:`n" + ($problems -join "`n")) }
    foreach ($e in $todo) {
        Write-Host "rollback $($e.name): junction -> $($e.backup)"
        if ($Execute) {
            $leaf = Split-Path -Leaf $e.source
            if (Test-IsLink $e.source) {
                # Move the junction aside first so a failed restore never leaves only a backup.
                $aside = "$($e.source).rollback-$Stamp"
                [IO.Directory]::Move($e.source, $aside)
                try {
                    Rename-Item -LiteralPath $e.backup -NewName $leaf
                } catch {
                    [IO.Directory]::Move($aside, $e.source)
                    throw
                }
                try { [IO.Directory]::Delete($aside) }   # removes the link only
                catch { Write-Warning "could not remove the old junction $aside; delete it by hand (it is only a link)" }
            } else {
                Rename-Item -LiteralPath $e.backup -NewName $leaf
            }
        }
    }
    exit 0
}

if ($Execute) { Assert-Idle }
$Stamp = Get-Date -Format 'yyyyMMddTHHmmss'
$log = [IO.Path]::Combine($MigDir, "robocopy-$Stamp.log")
$script:entries = @()
$planned = @()
foreach ($name in $Names) {
    $src = Join-Path $Checkout $name
    $dst = Join-Path $Lake $name
    if (Test-IsLink $src) { Write-Host "skip ${name}: already a link"; continue }
    if (-not (Test-Path -LiteralPath $src -PathType Container)) { Write-Host "skip ${name}: no folder at $src"; continue }
    if ((Test-Path -LiteralPath $dst) -and @(Get-ChildItem -LiteralPath $dst -Force).Count) {
        throw "$dst is not empty; refusing to merge into it. Nothing was changed for $name."
    }
    $links = @(Get-ChildItem -LiteralPath $src -Recurse -Force -Attributes ReparsePoint -ErrorAction SilentlyContinue | Where-Object { Test-LinkItem $_ })
    if ($links.Count) {
        $msg = "inside ${name}: " + (($links | Select-Object -First 20 | ForEach-Object { $_.FullName }) -join '; ') + " (robocopy /XJ will NOT copy what these point to)"
        if ($Force) { Write-Warning $msg } else { throw "Junction/symlink $msg. Move or remove them, or pass -Force." }
    }
    $tree = Get-Tree $src
    Write-Host ("plan {0}: {1} files, {2:N2} GB -> {3}" -f $name, $tree.Count, ($tree.Bytes / 1GB), $dst)
    $planned += [pscustomobject]@{ Name = $name; Src = $src; Dst = $dst; Tree = $tree }
}
if (-not $Execute) { Write-Host 'Dry run: nothing changed. Re-run with -Execute.'; exit 0 }
if (-not $planned.Count) { Write-Host 'Nothing to move.'; exit 0 }

$total = [int64]0
foreach ($p in $planned) { $total += $p.Tree.Bytes }
$need = [int64]($total * 1.05)
$free = ([IO.DriveInfo]::new([IO.Path]::GetPathRoot($Lake))).AvailableFreeSpace
if ($free -lt $need) { throw ("Not enough space on the lake: need {0:N1} GB, free {1:N1} GB" -f ($need / 1GB), ($free / 1GB)) }
New-Item -ItemType Directory -Force -Path $MigDir | Out-Null

# Test-only hook: GB_NAS_MOVE_TEST_CORRUPT=<root name> flips a byte in that root's lake copy,
# and only when the lake is under the temp folder.
$corruptName = $env:GB_NAS_MOVE_TEST_CORRUPT
if ($corruptName) {
    if (Test-Inside $Lake (Resolve-Long ([IO.Path]::GetTempPath()))) {
        Write-Warning "GB_NAS_MOVE_TEST_CORRUPT is set: deliberately corrupting the lake copy of '$corruptName' (test hook)."
    } else {
        Write-Warning "GB_NAS_MOVE_TEST_CORRUPT ignored: the lake is not under the temp folder."
        $corruptName = $null
    }
}

try {
    foreach ($p in $planned) {
        Write-Host "copy $($p.Name) ..."
        robocopy $p.Src $p.Dst /E /COPY:DAT /DCOPY:T /MT:16 /R:1 /W:1 /XJ /NP /NFL /NDL "/LOG+:$log" | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "robocopy failed for $($p.Name) (exit $LASTEXITCODE), see $log. $($p.Src) is untouched." }
        $copy = Get-Tree $p.Dst
        if ($copy.Count -ne $p.Tree.Count -or $copy.Bytes -ne $p.Tree.Bytes) {
            throw "Verify failed for $($p.Name): source $($p.Tree.Count) files/$($p.Tree.Bytes) bytes, copy $($copy.Count)/$($copy.Bytes). $($p.Src) is untouched."
        }
        $rels = @()
        if ($p.Tree.Count -gt 0) {
            $pick = @($p.Tree.Files | Get-Random -Count ([Math]::Min($SampleSize, $p.Tree.Count)))
            $rels = @($pick | ForEach-Object { [IO.Path]::GetRelativePath($p.Src, $_.FullName) })
        }
        if ($corruptName -and $corruptName -ieq $p.Name) {
            $victim = Get-ChildItem -LiteralPath $p.Dst -Recurse -File -Force | Where-Object { $_.Length -gt 0 } | Select-Object -First 1
            if ($victim) {
                $b = [IO.File]::ReadAllBytes($victim.FullName); $b[0] = $b[0] -bxor 0xFF
                [IO.File]::WriteAllBytes($victim.FullName, $b)
                $vrel = [IO.Path]::GetRelativePath($p.Dst, $victim.FullName)
                if ($rels -notcontains $vrel) { $rels += $vrel }
            }
        }
        foreach ($rel in $rels) {
            $a = (Get-FileHash -LiteralPath (Join-Path $p.Src $rel) -Algorithm SHA256).Hash
            $b = (Get-FileHash -LiteralPath (Join-Path $p.Dst $rel) -Algorithm SHA256).Hash
            if ($a -ne $b) { throw "Hash mismatch for $rel. $($p.Src) is untouched." }
        }
        # Writers during the copy? Re-scan the source just before the rename (also with -Force).
        $again = Get-Tree $p.Src
        if ($again.Count -ne $p.Tree.Count -or $again.Bytes -ne $p.Tree.Bytes -or $again.Newest -ne $p.Tree.Newest) {
            throw "source changed during copy; re-run ($($p.Name)). $($p.Src) is untouched."
        }
        $backup = "$($p.Src).ssd-backup-$Stamp"
        $entry = [ordered]@{ name = $p.Name; source = $p.Src; lake = $p.Dst; backup = $backup; files = $p.Tree.Count; bytes = $p.Tree.Bytes }
        # Record the intent in the (required) local manifest BEFORE touching the folder. If this
        # fails nothing has changed. Rollback treats "pending, never renamed" (real source folder,
        # no backup) as "already rolled back".
        $wasTouched = $script:manifestTouched
        $script:entries += $entry
        $script:manifestTouched = $true
        try { Write-Manifest } catch {
            $script:entries = @($script:entries | Where-Object { $_.name -ne $p.Name })
            $script:manifestTouched = $wasTouched
            throw
        }
        $renamed = $false
        try {
            Rename-Item -LiteralPath $p.Src -NewName (Split-Path -Leaf $backup)
            $renamed = $true
            New-Item -ItemType Junction -Path $p.Src -Target $p.Dst | Out-Null
        } catch {
            $err = $_
            if ($renamed) {
                # Undo: never leave only <name>.ssd-backup-<stamp>.
                if (Test-IsLink $p.Src) { [IO.Directory]::Delete($p.Src) }
                try {
                    Rename-Item -LiteralPath $backup -NewName (Split-Path -Leaf $p.Src)
                } catch {
                    # Could not put the folder back: make it reachable under its name through the lake copy.
                    Write-Warning "could not rename $backup back: $($_.Exception.Message). Trying a junction to $($p.Dst) instead."
                    try { New-Item -ItemType Junction -Path $p.Src -Target $p.Dst | Out-Null }
                    catch { Write-Warning "fallback junction failed too; the data is in $backup and $($p.Dst)." }
                    throw $err
                }
            }
            $script:entries = @($script:entries | Where-Object { $_.name -ne $p.Name })
            try { Write-Manifest } catch { Write-Warning "could not update the manifest after undo: $($_.Exception.Message)" }
            throw $err
        }
        try { Write-Manifest } catch { Write-Warning "could not refresh the manifest: $($_.Exception.Message)" }
        Write-Host "moved $($p.Name): $($p.Src) -> $($p.Dst) (backup $backup)"
    }
} finally {
    if ($script:manifestTouched) { Write-Host "STAMP $Stamp" }
    try { Write-Manifest } catch { Write-Warning "could not write the manifest: $($_.Exception.Message)" }
}
