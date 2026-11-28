#!/bin/bash
# Back up one "set" onto the btrfs backup disk, then snapshot it.
#
#   backup-btrfs.sh <set>        e.g.  backup-btrfs.sh home
#
# Replaces rsnapshot. For each set:
#   1. rsync the sources into   <disk>/btrfs/<set>/latest/       (a btrfs subvolume)
#   2. btrbk takes a read-only snapshot of latest/ into  <disk>/btrfs/<set>/snapshots/
#      and deletes old snapshots according to the retention in /etc/btrbk/btrbk.conf
#      (that is where the hourly / daily / weekly / monthly / yearly rotation happens).
#
# Per-set config lives in /etc/backup-btrfs/:
#   <set>.sources   one source path per line (trailing / = copy the contents)
#   <set>.exclude   rsync exclude patterns (optional)
#
# Log: /var/log/backup-btrfs-<set>.log      Install: see README.md

set -uo pipefail

SET="${1:-}"
CONF_DIR=/etc/backup-btrfs
BTRBK_CONF=/etc/btrbk/btrbk.conf
DISK="${BACKUP_DISK:-/mnt/backup}"   # active backup disk (often a symlink); override with BACKUP_DISK=
LOG="/var/log/backup-btrfs-${SET:-unknown}.log"

ts()  { date '+%Y-%m-%dT%H:%M:%S'; }
log() { echo "$(ts) [$SET] $*"; }
die() { log "ERROR $*"; exit 1; }

[ -n "$SET" ] || { echo "usage: $0 <set>   (sets: $(cd "$CONF_DIR" 2>/dev/null && ls *.sources | sed 's/\.sources$//' | tr '\n' ' '))" >&2; exit 2; }
[ "$(id -u)" -eq 0 ] || { echo "must run as root" >&2; exit 2; }

exec >>"$LOG" 2>&1

SOURCES="$CONF_DIR/$SET.sources"
EXCLUDES="$CONF_DIR/$SET.exclude"
[ -f "$SOURCES" ] || die "no such set: $SOURCES missing"

# one run per set at a time (other sets may run in parallel)
exec 9>"/run/lock/backup-btrfs-$SET.lock"
flock -n 9 || { log "previous run still going, skipping"; exit 0; }

# --- the backup disk must be mounted, be btrfs, and carry the marker file ---
# Three independent checks so a missing/locked disk can never make us write into
# the empty mount-point folder on / (and fill the root disk).
MARKER=BACKUP_DRIVE                       # created once per disk, see README.md, setup step 4
REAL_DISK=$(readlink -f "$DISK") || die "$DISK does not resolve"
mountpoint -q "$REAL_DISK"       || die "backup disk not mounted at $REAL_DISK (unlocked after reboot?)"
FSTYPE=$(findmnt -n -o FSTYPE --target "$REAL_DISK")
[ "$FSTYPE" = btrfs ]            || die "$REAL_DISK is $FSTYPE, expected btrfs"
[ -f "$REAL_DISK/$MARKER" ]      || die "marker file $REAL_DISK/$MARKER missing, not a backup disk?"

DEST="$REAL_DISK/btrfs/$SET/latest"
btrfs subvolume show "$DEST" >/dev/null 2>&1 || die "$DEST is not a btrfs subvolume (see README.md)"

# --- sources: every one must exist and be non-empty ---
# Guards against an unmounted NAS share showing up as an empty folder:
# rsync --delete would then empty latest/ (the snapshots would still have the data).
SRC_LIST=()
while IFS= read -r src || [ -n "$src" ]; do
  src="${src%%#*}"; src="${src%"${src##*[![:space:]]}"}"      # strip comments + trailing space
  [ -n "$src" ] || continue
  [ -d "$src" ] || die "source missing: $src"
  [ -n "$(find "$src" -mindepth 1 -maxdepth 1 -print -quit 2>/dev/null)" ] || die "source is empty (not mounted?): $src"
  SRC_LIST+=("$src")
done <"$SOURCES"
[ "${#SRC_LIST[@]}" -gt 0 ] || die "no sources in $SOURCES"

# --- 1. rsync into latest/ ---
# --relative           keep full paths: latest/home/<user>/...  (like rsnapshot)
# --inplace --no-whole-file
#                      rewrite only the changed blocks of a changed file, so the
#                      snapshots keep sharing the unchanged blocks (big space saver
#                      for large files that change a little)
RSYNC_ARGS=(-aH --numeric-ids --relative --delete --delete-excluded --inplace --no-whole-file)
[ -f "$EXCLUDES" ] && RSYNC_ARGS+=(--exclude-from="$EXCLUDES")

log "rsync start: ${SRC_LIST[*]} -> $DEST/"
START=$(date +%s)
# --stats goes to stdout (captured below); rsync's warnings/errors go to stderr (= the log)
STATS=$(rsync "${RSYNC_ARGS[@]}" --stats --human-readable "${SRC_LIST[@]}" "$DEST/")
RC=$?
# 24 = some files vanished during the copy (normal for live data)
if [ "$RC" -ne 0 ] && [ "$RC" -ne 24 ]; then
  die "rsync failed (exit $RC), NOT taking a snapshot"
fi
log "rsync done (exit $RC) in $(( $(date +%s) - START ))s"
# one-line summary, read by backup-btrfs-status.sh:
#   stats: total 224.12G in 1,234 files | copied this run 1.23M in 5 files | deleted 0
stat_val() { printf '%s\n' "$STATS" | sed -n "s/^$1: *\([^ ]*\).*/\1/p" | head -1; }
log "stats: total $(stat_val 'Total file size') in $(stat_val 'Number of files') files" \
    "| copied this run $(stat_val 'Total transferred file size') in $(stat_val 'Number of regular files transferred') files" \
    "| deleted $(stat_val 'Number of deleted files')"

# --- 2. snapshot + rotation (btrbk) ---
# Only this set's group is touched. btrbk names the snapshot <set>.YYYYMMDDTHHMM
# and prunes old ones per snapshot_preserve in btrbk.conf.
# btrbk group names can't contain '.', so e.g. a set "dropbox.work" -> group dropbox-work.
btrbk -c "$BTRBK_CONF" -q run "${SET//./-}" || die "btrbk failed"
log "snapshot done; now $(ls -1 "$REAL_DISK/btrfs/$SET/snapshots" | wc -l) snapshots"

# --- 3. by-date/: easy-to-scan names for browsing ---
# btrbk only supports names like  home.20261127T1654  (it parses them for retention),
# so keep a folder of relative symlinks named  2026-11-27_16-54  pointing at the snapshots.
# Rebuilt from scratch each run, so pruned snapshots drop out.
BYDATE="$REAL_DISK/btrfs/$SET/by-date"
mkdir -p "$BYDATE"
find "$BYDATE" -mindepth 1 -maxdepth 1 -type l -delete
for snap in "$REAL_DISK/btrfs/$SET/snapshots/$SET".*; do
  [ -d "$snap" ] || continue
  stamp="${snap##*/$SET.}"                      # 20261127T1654  or  20261127T1654_1
  if [[ "$stamp" =~ ^([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})(_[0-9]+)?$ ]]; then
    m=("${BASH_REMATCH[@]}")
    ln -s "../snapshots/${snap##*/}" "$BYDATE/${m[1]}-${m[2]}-${m[3]}_${m[4]}-${m[5]}${m[6]}"
  fi
done
