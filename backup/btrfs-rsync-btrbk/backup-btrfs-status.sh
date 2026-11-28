#!/bin/bash
# Friendly overview of the btrfs backups: disk, each set's snapshots, last run, errors.
#
#   backup-btrfs-status.sh              all sets
#   backup-btrfs-status.sh home         one (or more) sets
#   sudo backup-btrfs-status.sh -s      also show how much space each snapshot holds on its
#                                       own ("excl"); slow, it walks every file
#
# Read-only, changes nothing.   Install: sudo install -m 755 backup-btrfs-status.sh /usr/local/bin/

DISK="${BACKUP_DISK:-/mnt/backup}"
CONF_DIR=/etc/backup-btrfs

SIZES=0
if [ "${1:-}" = -s ]; then SIZES=1; shift; fi
if [ "$SIZES" = 1 ] && [ "$(id -u)" -ne 0 ]; then echo "-s needs sudo" >&2; exit 2; fi

age() {          # seconds -> "35m", "5h", "12d"
  local s=$1
  if   [ "$s" -lt 3600 ];   then echo "$((s / 60))m"
  elif [ "$s" -lt 172800 ]; then echo "$((s / 3600))h"
  else                           echo "$((s / 86400))d"; fi
}

# --- disk ---
REAL=$(readlink -f "$DISK")
echo "Backup disk: $DISK -> $REAL"
if ! mountpoint -q "$REAL"; then
  echo "  NOT MOUNTED (locked after reboot? unplugged?)"
  exit 1
fi
echo "  $(cat "$REAL/BACKUP_DRIVE" 2>/dev/null || echo 'WARNING: no BACKUP_DRIVE marker, backups will refuse to run')"
echo "  filesystem: $(findmnt -n -o FSTYPE,OPTIONS --target "$REAL" | awk '{print $1}')"
df -h --output=size,used,avail,pcent "$REAL" | tail -1 |
  awk '{print "  size " $1 "   used " $2 "   free " $3 "   (" $4 " full)"}'
CRON=$(ls /etc/cron.d/backup-btrfs* 2>/dev/null)
case "$CRON" in
  /etc/cron.d/backup-btrfs) echo "  cron: ENABLED" ;;
  "")                       echo "  cron: not installed" ;;
  *)                        echo "  cron: DISABLED ($CRON)" ;;
esac

# --- sets ---
if [ $# -gt 0 ]; then
  SETS=("$@")
else
  SETS=()
  for f in "$CONF_DIR"/*.sources; do s=${f##*/}; SETS+=("${s%.sources}"); done
fi

NOW=$(date +%s)
for SET in "${SETS[@]}"; do
  echo
  echo "== $SET"
  SNAPDIR="$REAL/btrfs/$SET/snapshots"
  LOG="/var/log/backup-btrfs-$SET.log"

  if pgrep -f "backup-btrfs.sh $SET\$" >/dev/null; then
    # size of latest/ on the backup disk = how much is there so far.  du walks every
    # file, so cap it; without sudo, unreadable folders (e.g. parts of /etc) are skipped.
    SOFAR=$(timeout 60 du -sh "$REAL/btrfs/$SET/latest" 2>/dev/null | cut -f1)
    echo "  RUNNING now, copied so far: ${SOFAR:-? (du took too long)}"
  fi
  if [ -r "$LOG" ]; then
    echo "  last log:   $(tail -1 "$LOG")"
    # sizes from the last successful rsync (logged by backup-btrfs.sh)
    STAT=$(grep ' stats: ' "$LOG" | tail -1)
    [ -n "$STAT" ] && echo "  size:       ${STAT#* stats: }   (as of ${STAT%% *})"
    ERR=$(grep ERROR "$LOG" | tail -1)
    [ -n "$ERR" ] && echo "  last error: $ERR"
  else
    echo "  no log yet ($LOG)"
  fi

  SNAPS=()
  for d in "$SNAPDIR/$SET".*; do [ -d "$d" ] && SNAPS+=("$d"); done
  if [ "${#SNAPS[@]}" -eq 0 ]; then
    echo "  no snapshots yet"
    continue
  fi
  echo "  ${#SNAPS[@]} snapshots   (browse: $REAL/btrfs/$SET/by-date/)"

  for d in "${SNAPS[@]}"; do
    stamp="${d##*/$SET.}"                                  # 20261127T1654[_N]
    if [[ "$stamp" =~ ^([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})(_[0-9]+)?$ ]]; then
      m=("${BASH_REMATCH[@]}")
      name="${m[1]}-${m[2]}-${m[3]}_${m[4]}-${m[5]}${m[6]}"
      t=$(date -d "${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}" +%s)
      line=$(printf '    %-18s %s  %5s ago' "$name" "$(date -d "@$t" +%a)" "$(age $((NOW - t)))")
    else
      line=$(printf '    %-18s (unrecognised name)' "${d##*/}")
    fi
    if [ "$SIZES" = 1 ]; then
      excl=$(btrfs filesystem du -s "$d" 2>/dev/null | awk 'NR==2 {print $2}')
      line="$line   excl ${excl:-?}"
    fi
    echo "$line"
  done
done
