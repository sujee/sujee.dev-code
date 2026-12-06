#!/bin/bash
# Self-test for backup-btrfs.sh and backup-btrfs-status.sh on a throwaway btrfs image.
# Never touches the real backup disk, /etc/backup-btrfs or /etc/btrbk.
#
#   sudo ./test-backup-btrfs.sh                 test the scripts next to this file (the repo copy)
#   sudo ./test-backup-btrfs.sh /usr/local/bin  test the installed copies
#
# Creates a 1 GB image in a temp folder, mounts it, runs the real script against it with the
# paths pointed at the test folder, checks the results, then unmounts and deletes everything.
# Takes about 10 seconds.  Exit 0 = all checks passed.

set -u
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 2; }
command -v btrbk >/dev/null || { echo "btrbk not installed" >&2; exit 2; }

SRC_DIR="${1:-$(cd "$(dirname "$0")" && pwd)}"
SCRIPT="$SRC_DIR/backup-btrfs.sh"
STATUS="$SRC_DIR/backup-btrfs-status.sh"
[ -f "$SCRIPT" ] || { echo "not found: $SCRIPT" >&2; exit 2; }

T=$(mktemp -d /tmp/backup-btrfs-test.XXXXXX)
cleanup() { umount "$T/mnt" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT

PASS=0; FAIL=0
check() {        # check "description" <command...>
  local desc=$1; shift
  if "$@" >/dev/null 2>&1; then echo "  PASS  $desc"; PASS=$((PASS + 1))
  else                          echo "  FAIL  $desc"; FAIL=$((FAIL + 1)); fi
}

echo "Testing $SCRIPT"
echo "  (temp folder: $T)"

# --- throwaway disk, laid out like the real one ---
mkdir -p "$T"/{mnt,conf,src/a,src/b}
truncate -s 1G "$T/disk.img"
mkfs.btrfs -q "$T/disk.img"
mount -o loop,compress=zstd "$T/disk.img" "$T/mnt"
ln -s "$T/mnt" "$T/disk"                                  # plays the active-disk symlink
echo "test disk" >"$T/mnt/BACKUP_DRIVE"
mkdir -p "$T/mnt/btrfs/t.x/snapshots"                     # '.' in the name, e.g. dropbox.work
btrfs subvolume create "$T/mnt/btrfs/t.x/latest" >/dev/null

# --- a test set: two sources, one exclude ---
echo v1 >"$T/src/a/file"; echo keep >"$T/src/b/other"; echo junk >"$T/src/a/skip.tmp"
printf '%s\n' '# test set' "$T/src/a/" "$T/src/b/" >"$T/conf/t.x.sources"
printf '%s\n' '*.tmp' >"$T/conf/t.x.exclude"
cat >"$T/btrbk.conf" <<EOF
timestamp_format        long
snapshot_preserve_min   latest
volume $T/disk/btrfs
  subvolume t.x/latest
    group               t-x
    snapshot_dir        t.x/snapshots
    snapshot_name       t.x
    snapshot_preserve   48h 14d 8w 12m
EOF

# the real script, with its paths pointed at the test folder
sed -e "s|^CONF_DIR=.*|CONF_DIR=$T/conf|" \
    -e "s|^BTRBK_CONF=.*|BTRBK_CONF=$T/btrbk.conf|" \
    -e "s|^DISK=.*|DISK=$T/disk|" \
    -e "s|^LOG=.*|LOG=$T/test.log|" \
    -e "s|/run/lock/backup-btrfs-|$T/lock-|" "$SCRIPT" >"$T/run.sh"
run() { bash "$T/run.sh" t.x; }
snaps() { ls -1d "$T/mnt/btrfs/t.x/snapshots/t.x."* 2>/dev/null; }

echo
echo "Backups:"
check "first run succeeds"                 run
check "first run made 1 snapshot"          test "$(snaps | wc -l)" -eq 1
FIRST=$(snaps | head -1)
check "snapshot is read-only"              sh -c "btrfs property get -ts '$FIRST' ro | grep -q true"
check "excluded file not copied"           test ! -e "$FIRST$T/src/a/skip.tmp"
check "by-date link YYYY-MM-DD_HH-MM"      sh -c "ls '$T/mnt/btrfs/t.x/by-date' | grep -Eq '^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}$'"
check "files readable through by-date"     sh -c "cat '$T/mnt/btrfs/t.x/by-date/'*'$T/src/a/file' | grep -q v1"

# different size: rsync skips files whose size and mtime (whole seconds) both match,
# and this write can land in the same second as the first run
echo v2-changed >"$T/src/a/file"
check "second run succeeds"                run
NEWEST=$(snaps | tail -1)
check "second run made a new snapshot"     test "$NEWEST" != "$FIRST"
check "old snapshot still has old content" grep -qx v1 "$FIRST$T/src/a/file"
check "new snapshot has new content"       grep -qx v2-changed "$NEWEST$T/src/a/file"
check "by-date matches snapshots"          test "$(ls "$T/mnt/btrfs/t.x/by-date" | wc -l)" -eq "$(snaps | wc -l)"
check "rsync totals logged"                grep -Eq 'stats: total [0-9.]+[KMGT]? in [0-9,]+ files \| copied this run' "$T/test.log"

echo
echo "Safety checks (each run must refuse and write nothing):"
N=$(snaps | wc -l)
rm "$T/src/b/other"
check "refuses when a source is empty"     sh -c "! bash '$T/run.sh' t.x"
echo keep >"$T/src/b/other"
mv "$T/mnt/BACKUP_DRIVE" "$T/mnt/BACKUP_DRIVE.off"
check "refuses without BACKUP_DRIVE"       sh -c "! bash '$T/run.sh' t.x"
mv "$T/mnt/BACKUP_DRIVE.off" "$T/mnt/BACKUP_DRIVE"
check "refuses an unknown set"             sh -c "! bash '$T/run.sh' no-such-set"
umount "$T/mnt"
check "refuses when disk not mounted"      sh -c "! bash '$T/run.sh' t.x"
check "nothing written to unmounted dir"   test -z "$(ls -A "$T/mnt")"
mount -o loop "$T/disk.img" "$T/mnt"
check "no snapshots taken by refused runs" test "$(snaps | wc -l)" -eq "$N"
check "errors were logged"                 test "$(grep -c ERROR "$T/test.log")" -ge 3

if [ -f "$STATUS" ]; then
  echo
  echo "Status script:"
  sed -e "s|^DISK=.*|DISK=$T/disk|" -e "s|^CONF_DIR=.*|CONF_DIR=$T/conf|" \
      -e "s|LOG=\"/var/log/backup-btrfs-\$SET.log\"|LOG=\"$T/test.log\"|" "$STATUS" >"$T/status.sh"
  check "status shows the set's size"      sh -c "bash '$T/status.sh' | grep -q 'size: *total'"
  check "status script runs"               bash "$T/status.sh"
  check "status lists the snapshots"       sh -c "bash '$T/status.sh' | grep -q '$(snaps | wc -l) snapshots'"
  btrfs quota enable "$T/mnt" && btrfs quota rescan -w "$T/mnt" >/dev/null 2>&1
  check "status -s shows total + excl (quotas)" sh -c "bash '$T/status.sh' -s | grep -Eq 'total +[0-9.]+[KMG]?i?B +excl +[0-9.]+[KMG]?i?B'"
  check "status (no -s) shows sizes as root"   sh -c "bash '$T/status.sh' | grep -Eq 'total +[0-9.]+[KMG]?i?B +excl'"
fi

echo
if [ "$FAIL" -eq 0 ]; then echo "ALL $PASS CHECKS PASSED"; exit 0
else echo "$FAIL FAILED, $PASS passed   (log: rerun with the cleanup commented out to inspect $T)"; exit 1; fi
