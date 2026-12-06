# Versioned backups with rsync + btrfs snapshots + btrbk

A small replacement for rsnapshot. `rsync` copies the data onto a btrfs backup disk, and
[btrbk](https://digint.ch/btrbk/) takes a read-only snapshot after each run and removes the old
ones based on a retention policy (hourly / daily / weekly / monthly / yearly).

Blog post: TODO: link once published

## Why not plain rsnapshot

| | rsnapshot on ext4 | rsync + btrbk on btrfs |
|---|---|---|
| Detects rotten files on the backup disk | No | Yes: checksums on every block, monthly `btrfs scrub` |
| Make / delete a version | `cp -al` / `rm -rf` of millions of hardlinks (slow) | Snapshot create / delete: instant |
| Big file that changed a little | Whole new copy per version | Only the changed blocks (`rsync --inplace`) |
| Old versions can be modified by accident | Yes (hardlinked files) | No, snapshots are read-only |
| Compression | No | `zstd` |
| Browse old versions as folders | `daily.1/...` | `by-date/2026-11-27_03-00/...` |

rsync still does the copying and still scans every source file on each run, so the
copy itself isn't faster. The savings come from the steps around the copy.

## Layout on the backup disk

```text
/mnt/backup  ->  /mnt/backup-disk1           symlink to the active disk (makes rotating disks easy)
├── BACKUP_DRIVE                             marker file: scripts refuse to write without it
└── btrfs/
    └── home/                                one folder per "set"
        ├── latest/                          btrfs subvolume, rsync writes here
        ├── snapshots/
        │   ├── home.20261127T0000/          read-only snapshots, btrbk's naming
        │   └── home.20261127T0200/
        └── by-date/                         same snapshots, human-friendly names (symlinks)
            ├── 2026-11-27_00-00 -> ../snapshots/home.20261127T0000
            └── 2026-11-27_02-00 -> ../snapshots/home.20261127T0200
```

Each run of `backup-btrfs.sh <set>`:

1. **Safety checks.** The disk must be mounted, be btrfs, and have the `BACKUP_DRIVE` marker,
   so a locked or unplugged disk can't make the backup fill `/`. Every source must exist and
   be non-empty, so an unmounted network share can't empty the backup through `rsync --delete`.
2. `rsync` the sources into `<set>/latest/`.
3. `btrbk run <set>`: one read-only snapshot of `latest/`, then prune by retention.
   If rsync failed, no snapshot is taken.
4. Rebuild `<set>/by-date/` links.

There's one cron line per set. Nothing decides whether a run is "hourly" or "daily": each
snapshot gets a timestamp, and btrbk's `snapshot_preserve 48h 14d 8w 12m` decides afterwards
which ones to keep.

## Files

| File | Install to |
|---|---|
| [backup-btrfs.sh](backup-btrfs.sh) | `/usr/local/bin/` |
| [backup-btrfs-status.sh](backup-btrfs-status.sh) | `/usr/local/bin/`: read-only overview of disk, sets, snapshots |
| [test-backup-btrfs.sh](test-backup-btrfs.sh) | don't install; self-test on a throwaway btrfs image |
| [config/etc/btrbk/btrbk.conf](config/etc/btrbk/btrbk.conf) | `/etc/btrbk/btrbk.conf`: retention per set |
| [config/etc/backup-btrfs/](config/etc/backup-btrfs/) | `/etc/backup-btrfs/`: `<set>.sources`, `<set>.exclude` |
| [config/etc/cron.d/backup-btrfs](config/etc/cron.d/backup-btrfs) | `/etc/cron.d/backup-btrfs`: schedule |
| [config/etc/fstab.example](config/etc/fstab.example) | a line for `/etc/fstab` |

The disk path defaults to `/mnt/backup`. Change `DISK` in both scripts and `volume` in
`btrbk.conf`, or set `BACKUP_DISK=...` when you run the scripts.

## Try it first (no real disk needed)

The self-test creates a 1 GB btrfs image, runs the real script against it, checks
snapshots, retention, `by-date/` links and every safety check, then deletes it all.
It takes about 10 seconds.

```bash
sudo apt install -y btrbk btrfs-progs rsync
sudo ./test-backup-btrfs.sh
```

## Setup

Tested on Ubuntu. **Formatting erases the disk.**

### 1. Install tools

```bash
sudo apt install -y btrbk btrfs-progs rsync

# Ubuntu's btrbk package enables its own daily timer. It would snapshot every set
# WITHOUT running rsync first, so turn it off: backup-btrfs.sh is the only thing that runs btrbk.
sudo systemctl disable --now btrbk.timer
```

### 2. Format the disk as btrfs

```bash
lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINTS,MODEL     # be sure which device it is
sudo mkfs.btrfs -L backup-disk1 /dev/sdX              # or /dev/mapper/luks-... for an encrypted disk
```

### 3. Mount with compression

Add a line like [fstab.example](config/etc/fstab.example), then:

```bash
sudo mkdir -p /mnt/backup-disk1
sudo systemctl daemon-reload && sudo mount -a
findmnt /mnt/backup-disk1            # FSTYPE btrfs, OPTIONS include compress=zstd
```

### 4. Create the layout

```bash
D=/mnt/backup-disk1
echo "backup disk: backup-disk1, btrfs since $(date +%F)" | sudo tee $D/BACKUP_DRIVE
for s in home dropbox; do
  sudo mkdir -p $D/btrfs/$s/snapshots
  sudo btrfs subvolume create $D/btrfs/$s/latest      # must be a subvolume, not mkdir
done
sudo ln -s /mnt/backup-disk1 /mnt/backup
```

### 5. Install scripts and config

```bash
sudo install -m 755 backup-btrfs.sh backup-btrfs-status.sh /usr/local/bin/
sudo mkdir -p /etc/btrbk /etc/backup-btrfs
sudo cp config/etc/btrbk/btrbk.conf /etc/btrbk/
sudo cp config/etc/backup-btrfs/*   /etc/backup-btrfs/

sudo btrbk -c /etc/btrbk/btrbk.conf -n -v run        # dry run: parses config, changes nothing
```

### 6. First run, then cron

The first run copies everything and can take hours. Enable cron after it finishes, so
scheduled runs don't compete with it for the disk.

```bash
sudo /usr/local/bin/backup-btrfs.sh home; echo "exit $?"
tail /var/log/backup-btrfs-home.log
backup-btrfs-status.sh

sudo cp config/etc/cron.d/backup-btrfs /etc/cron.d/
```

### 7. Turn on quotas (optional: instant per-snapshot sizes)

Despite the name, btrfs "quotas" here **limit nothing**. They make btrfs keep a running count
of the space each subvolume and snapshot uses, so `sudo backup-btrfs-status.sh` can show every
snapshot's size instantly. Without them, sizes need a slow walk over every file (`-s`).

```bash
sudo btrfs quota enable /mnt/backup/
sudo btrfs quota rescan -s /mnt/backup/    # "no rescan operation in progress" = counting finished
```

Costs a little extra bookkeeping per write and per snapshot deletion (unnoticeable on a backup
disk). While a rescan runs the numbers are wrong; the status script notices and skips them.
Quotas belong to the filesystem: do this once per backup disk.

## Checking status

`backup-btrfs-status.sh` is read-only. It shows the active disk, free space, whether cron is
on, and for each set: whether it's running, the last log line, data size and what the last
run copied (from rsync's totals, logged by `backup-btrfs.sh`), the last error, and every
snapshot with a readable date and age.

```bash
backup-btrfs-status.sh                 # all sets, newest 5 snapshots each
backup-btrfs-status.sh home            # one set
backup-btrfs-status.sh -a              # every snapshot
sudo backup-btrfs-status.sh            # + per-snapshot "total" and "excl" sizes (needs quotas, step 7)
sudo backup-btrfs-status.sh -s         # no quotas: slow per-file "excl" count instead
```

`excl` is the space only that snapshot holds (what deleting it frees); `total` is everything in it.

Output from a demo run on a 1 GB test image (paths shortened to `<demo>`). Between the two
snapshots one file changed and one was deleted, so the older snapshot holds 40 KiB that
nothing else does:

```text
$ sudo backup-btrfs-status.sh -s home
Backup disk: <demo>/backup -> <demo>/backup-disk1
  backup disk: backup-disk1, btrfs since 2026-11-27
  filesystem: btrfs
  size 1.0G   used 6.9M   free 904M   (1% full)
  cron: DISABLED (/etc/cron.d/backup-btrfs.disabled)

== home
  last log:   2026-11-27T18:22:56 [home] snapshot done; now 2 snapshots
  size:       total 760.02K in 49 files | copied this run 19 in 1 files | deleted 1   (as of 2026-11-27T18:22:56)
  2 snapshots   (browse: <demo>/backup-disk1/btrfs/home/by-date/)
    2026-11-27_18-21   Fri     1m ago   excl 40.00KiB
    2026-11-27_18-22   Fri     0m ago   excl 0.00B
```

While a set is copying, it also shows `RUNNING now, written: <size> since <time>` with the
current MB/s, taken from growth of used space on the backup disk (instant; with several sets
running at once it reports the total for all of them).

## Everyday use

```bash
ls /mnt/backup/btrfs/home/by-date/             # browse versions
cp -a /mnt/backup/btrfs/home/by-date/2026-11-20_02-00/home/<user>/notes.txt ~/   # restore

# keep a snapshot forever: btrbk only prunes inside snapshots/, so put it next to it
sudo btrfs subvolume snapshot -r /mnt/backup/btrfs/home/latest /mnt/backup/btrfs/home/keep-before-cleanup

# what each snapshot costs on its own ("Exclusive")
sudo btrfs filesystem du -s /mnt/backup/btrfs/home/snapshots/*
```

**Rotating disks:** pause cron, unmount, plug in and mount the other disk, then
`sudo ln -sfn /mnt/backup-diskN /mnt/backup` and resume. Each disk keeps its own snapshot
history, and the next run catches it up.

## Things to know

- Deleting a big file from the source frees no backup space until every snapshot that holds
  it has expired.
- btrfs behaves badly above ~90% full. Check with `sudo btrfs filesystem usage -h /mnt/backup/`.
- On a single disk, scrub can *detect* a corrupted data block but can't repair it (only
  metadata is stored twice). Restore that file from another backup disk.
- Linux only. macOS can't read btrfs.
