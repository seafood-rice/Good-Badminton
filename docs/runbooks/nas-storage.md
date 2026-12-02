# Runbook: Kestrel state on the QNAP (iSCSI lake)

Step 0 of `docs/superpowers/specs/2026-11-29-kestrel-storage-compute-architecture-design.md`.
Moves `videos/`, `outputs/` and `data/` (about 50 GB, 72k files) from the PC's SSD to an iSCSI
LUN on the QNAP, mounted as drive `K:`. Nothing is deleted by any step below until you choose to.

## What moves and what stays

| Folder | Where after the move |
|---|---|
| `videos/`, `outputs/`, `data/` | `K:\kestrel\<name>`; the checkout keeps a directory junction with the old name |
| `weights/`, `runs/`, `.venv/`, code | stay in the checkout on the SSD |

The junctions keep every stored absolute path (`D:\Dev\...\Good-badminton\outputs\...`, 332 files)
and every worktree junction that points at the main checkout working, unchanged.

Why a LUN and not an SMB share: only this PC uses the files; `data/racketdb` is 45k small files
(training), and the app's JSON stores rely on NTFS rename/lock behaviour. A LUN is a local NTFS
disk to Windows. Rule: **mount the LUN on this one PC only**; two hosts mounting one NTFS LUN
corrupts it.

Expect: this PC's link is 1 GbE (about 110 MB/s). Video reads need 3-6 MB/s. If the QNAP pool is
HDD without SSD cache, training over `racketdb` will be slower than the SSD; copy that dataset to
the SSD for long training runs.

## 1. QNAP side (QTS / QuTS hero web UI; menu names vary slightly by version)

1. **Storage & Snapshots > iSCSI & Fibre Channel > Create > iSCSI Target with a mapped LUN.**
   - Target name: `kestrel`.
   - CHAP: enable and set a user and secret (you type the secret again on Windows; keep it in your
     password manager).
   - LUN: name `kestrel-lake`, **block-based, thin provisioning**, about **500 GB**, on your main pool.
2. **iSCSI ACL** (same page, "iSCSI ACL" / "Default Policy"): set the default policy to *Deny*, then
   add a policy allowing **only this PC's initiator IQN** read/write. Get the IQN on the PC (as
   Administrator; the iSCSI service must be running, or the last command prints nothing):

   ```powershell
   Set-Service MSiSCSI -StartupType Automatic
   Start-Service MSiSCSI
   (Get-InitiatorPort | Where-Object ConnectionType -eq 'iSCSI').NodeAddress
   ```

   It looks like `iqn.1991-05.com.microsoft:<computer name>`.

3. Snapshots: schedule snapshots on the LUN (for example daily, keep 14).
4. Backup volume: create an **encrypted** volume or shared folder `kestrel-backup` with a snapshot
   schedule. It is the future target for Hybrid Backup Sync (spec section 4); nothing writes to it yet.

## 2. Windows side (PowerShell as Administrator)

The iSCSI service was started in section 1, step 2.

```powershell
New-IscsiTargetPortal -TargetPortalAddress 10.5.5.200
Get-IscsiTarget            # QNAP names it iqn.2004-04.com.qnap:<model>:iscsi.<target>.<id>
```

Connect (persistent, so it comes back after a reboot). Type the CHAP secret yourself; Windows
needs it to be 12-16 characters, and it is read without echoing:

```powershell
$iqn = '<NodeAddress from Get-IscsiTarget>'   # e.g. iqn.2004-04.com.qnap:ts-873a:iscsi.target-0.f59127
$sec = Read-Host 'CHAP secret' -AsSecureString
Connect-IscsiTarget -NodeAddress $iqn -IsPersistent $true -AuthenticationType ONEWAYCHAP -ChapUsername '<chap user>' -ChapSecret ([Net.NetworkCredential]::new('', $sec).Password)
```

`Target Error` (HRESULT `0xefff0012`) right away means the QNAP refused the login: CHAP left out
or wrong, or the ACL does not allow this IQN. Check the target's CHAP setting (select the target,
Action > Modify) and its iSCSI ACL policy, then connect again.

Initialise, format and mount as `K:`. The block below only accepts exactly one new (RAW) iSCSI
disk, so it cannot pick a disk that already holds data:

```powershell
$d = @(Get-Disk | Where-Object { $_.BusType -eq 'iSCSI' -and $_.PartitionStyle -eq 'RAW' })
if ($d.Count -ne 1) { throw "expected 1 new iSCSI disk, found $($d.Count)" }
$n = $d[0].Number
Set-Disk -Number $n -IsOffline $false
Set-Disk -Number $n -IsReadOnly $false
Initialize-Disk -Number $n -PartitionStyle GPT
New-Partition -DiskNumber $n -UseMaximumSize -DriveLetter K | Format-Volume -FileSystem NTFS -NewFileSystemLabel kestrel-lake
New-Item -ItemType Directory K:\kestrel
```

Boot order: `iscsicli BindPersistentVolumes` makes Windows services that depend on the iSCSI
service wait for `K:`. It does **not** hold back Docker Desktop, which starts at sign-in, and a
container cannot tell a missing drive from an empty folder. So after the first reboot, check the
mounts (step 5's `docker inspect`) and that the Matches list is not empty.

```powershell
iscsicli BindPersistentVolumes
```

## 3. Stop everything that writes to the folders

1. Check no analysis is running: open `http://localhost:5050/api/jobs` and expect no job whose
   status is running, queued or pending (finished jobs are listed too; they do not matter).
2. Stop the container, from the main checkout:

   ```powershell
   docker compose -p kestrel stop app
   ```

3. Stop any native `python app.py` (port 5050, and worktree preview servers such as 5071, whose
   `outputs`/`data` junctions point at the main checkout) and any detached build writing under
   `data/` (for the hit-dataset gaps build: `data\hit_dataset_gaps\stop_build.ps1`). The script
   refuses while it sees a Python process whose command line contains the checkout path.
4. Close Explorer windows and editors open inside those folders (they block the rename).

## 4. Move (dry run first)

From the main checkout `D:\Dev\Claude\Projects\good-badminton\Good-badminton`:

```powershell
pwsh -File scripts\nas_move_state.ps1 -Lake K:\kestrel
pwsh -File scripts\nas_move_state.ps1 -Lake K:\kestrel -Execute
```

The script, per folder: copies with robocopy (16 threads), checks file count and byte total, hashes
a 50-file sample, renames the original to `<name>.ssd-backup-<stamp>` and creates the junction. It
refuses to run while port 5050, the `kestrel` container or a Python process using the checkout is
up (`-IgnoreRunning` overrides that check only), refuses a non-empty target folder, refuses a folder
that contains junctions or symlinks of its own (robocopy would skip them; `-Force` overrides), and skips folders that are already junctions, so a re-run is safe. It
prints `STAMP <stamp>`. The manifest is written to both `<checkout>\.nas-move\<stamp>.json` and
`K:\kestrel\_migration\<stamp>.json` (the robocopy log is next to the latter), so a rollback works
even when the NAS is down. Just before renaming a folder it re-scans it and aborts that folder if
anything changed during the copy.

If it stops with an error, the folder it was working on keeps its original name or has its
junction. Folders it finished before the error stay moved, and it
still prints `STAMP <stamp>` and writes the manifest for them, so you can re-run (it skips them) or
roll them back. If a partial copy is left in `K:\kestrel\<name>`, delete
that copy (only the one on `K:`) and re-run; the script refuses a non-empty target on purpose.

## 5. Point Docker at the lake

Create or edit `.env` in the main checkout (gitignored):

```
GB_STATE_DIR=K:/kestrel
GB_WEIGHTS_DIR=D:/Dev/Claude/Projects/good-badminton/Good-badminton/weights
```

Docker Desktop is pointed at `K:` directly rather than through the junctions. Create `.env`
before you recreate the container: without it compose mounts the junctions, which Docker
Desktop cannot follow (`error while creating mount source path ... file exists`).

Docker Desktop only sees drives that existed when it started. If `K:` was mounted after Docker
Desktop started (always true the first time), restart it once; this also restarts your other
containers, which come back if their restart policy is `unless-stopped`:

```powershell
docker desktop restart
docker run --rm -v K:/kestrel:/lake alpine ls /lake   # must list _migration, data, outputs, videos
```

If that list lacks `_migration`, Docker is still on an empty placeholder: do not start Kestrel.
Then:

```powershell
docker compose -p kestrel up -d --force-recreate app
docker inspect kestrel --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{println}}{{end}}'
docker exec kestrel sh -c 'ls /app/videos | wc -l'   # your video count, never 0
```

Expect `K:/kestrel/videos -> /app/videos` (and outputs, data) and the checkout's `weights`.

## 6. Check

- `http://localhost:5050` opens; the Matches list shows your videos; one analysed match opens with
  its results; a library tag edit saves.
- Do not run a native `python app.py` next to the container: two processes would write the same
  JSON files and the app's locks only work inside one process.
- Failure path (container stopped first: `docker compose -p kestrel stop app`): take the disk
  offline, run the app, bring the disk back.

  ```powershell
  $n = (Get-Partition -DriveLetter K).DiskNumber
  Set-Disk -Number $n -IsOffline $true
  python app.py --port 5072     # must exit: "Kestrel cannot start: its data folders are not usable", naming videos
  (Get-Item .\videos -Force).LinkType   # still Junction (dangling), not a new empty folder
  Set-Disk -Number $n -IsOffline $false
  docker compose -p kestrel start app
  ```

## Rollback

```powershell
pwsh -File scripts\nas_move_state.ps1 -Lake K:\kestrel -Rollback -Stamp <stamp>            # dry run
pwsh -File scripts\nas_move_state.ps1 -Lake K:\kestrel -Rollback -Stamp <stamp> -Execute
```

Stop the container and any native app first (section 3); do not reach for `-IgnoreRunning` to get
past that check.

Removes the junctions and renames the backups back. The lake copy is kept. If the app wrote to the
lake after the move, the script lists the new or changed files and refuses until you copy them back
by hand (`-Force` rolls back anyway and leaves those files only on the NAS). It works with the NAS
offline (it reads the manifest from `<checkout>\.nas-move\`), but then it cannot check for new
files: once the NAS is back, compare `K:\kestrel\<name>` with the restored folder and copy back
anything written after the move. If a rollback stops part-way (for example a file open inside a backup folder), the folders done so
far are restored and the rest keep their junctions: clear the cause and run it again; finished
folders show "already rolled back". Then remove the two lines from `.env` and recreate the container.

By hand, if the script is unavailable (per folder, from the checkout):

```powershell
cmd /c rmdir videos                       # removes the junction only, never the NAS contents
Rename-Item videos.ssd-backup-<stamp> videos
```

## Cleaning up the SSD copy

The backup folders are gitignored (`/*.ssd-backup-*/`), but do not run `git clean -x` in the main
checkout while they exist.

Only after a week or so of normal use, and only when you decide to, delete the
`videos.ssd-backup-<stamp>`, `outputs.ssd-backup-<stamp>` and `data.ssd-backup-<stamp>` folders in
the checkout. This frees about 50 GB. It cannot be undone.
