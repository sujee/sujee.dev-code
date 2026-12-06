#!/bin/bash
# Friendly overview of the btrfs backups: disk, each set's snapshots, last run, errors.
#
#   backup-btrfs-status.sh              all sets
#   backup-btrfs-status.sh home         one (or more) sets
#   backup-btrfs-status.sh -a           all snapshots (default: the newest 5 per set, newest first)
#   sudo backup-btrfs-status.sh         + each snapshot's size: "total" = everything in it (on
#                                       disk, after compression), "excl" = space only it holds
#                                       (what deleting it frees).  Instant; needs btrfs quotas
#                                       (README, setup step 7) and sudo (btrfs shows them to root only)
#   sudo backup-btrfs-status.sh -s      same, but if quotas are off fall back to walking every
#                                       file (slow, excl only)
#
# Read-only, changes nothing.   Install: sudo install -m 755 backup-btrfs-status.sh /usr/local/bin/

DISK="${BACKUP_DISK:-/mnt/backup}"
CONF_DIR=/etc/backup-btrfs

SIZES=0
SHOW=5            # snapshots listed per set (newest first); -a = all
while [ $# -gt 0 ]; do
  case "$1" in
    -s) SIZES=1 ;;
    -a) SHOW=0 ;;
    -*) echo "unknown option $1  (options: -a all snapshots, -s slow sizes)" >&2; exit 2 ;;
    *)  break ;;
  esac
  shift
done
if [ "$SIZES" = 1 ] && [ "$(id -u)" -ne 0 ]; then echo "-s needs sudo" >&2; exit 2; fi
ROOT=0; [ "$(id -u)" -eq 0 ] && ROOT=1
QGROUPS=""        # "path total excl" per subvolume, from btrfs quotas (if on and up to date)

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
# snapshot sizes: read from btrfs quotas (instant), only possible as root
if [ "$ROOT" = 0 ]; then
  echo "  sizes: run with sudo to see each snapshot's size"
elif ! btrfs qgroup show "$REAL" >/dev/null 2>&1; then
  if [ "$SIZES" = 1 ]; then echo "  sizes: quotas off, using slow per-file count (excl only)"
  else echo "  sizes: quotas off on this disk (README, setup step 7), or -s for a slow count"; fi
elif btrfs quota rescan -s "$REAL" 2>/dev/null | grep -q 'rescan operation running'; then
  echo "  sizes: btrfs is still counting (quota rescan), try again later"
  SIZES=0
else
  QGROUPS=$(btrfs qgroup show --iec "$REAL" 2>/dev/null | awk 'NR > 2 && NF >= 4 {print $4, $2, $3}')
  btrfs qgroup show "$REAL" 2>&1 >/dev/null | grep -q inconsistent &&
    echo "  sizes: WARNING quota numbers marked inconsistent, run: sudo btrfs quota rescan $REAL"
fi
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
# sets with a backup running right now (progress below is disk-wide, so it can
# only be pinned on one set when that set is the only one running)
RUNNING_SETS=$(pgrep -af 'backup-btrfs\.sh [^ ]+$' | grep -v sudo | awk '{print $NF}' | sort -u | tr '\n' ' ')
N_RUNNING=$(echo $RUNNING_SETS | wc -w)

for SET in "${SETS[@]}"; do
  echo
  echo "== $SET"
  SNAPDIR="$REAL/btrfs/$SET/snapshots"
  LOG="/var/log/backup-btrfs-$SET.log"

  if pgrep -f "backup-btrfs.sh $SET\$" >/dev/null; then
    # Progress = growth of space used on the backup disk.  df is instant; du on latest/
    # stalls for a minute while rsync writes into it.  The disk holds only backups,
    # so with one set running, its growth is that set's copy.  Readings are kept in a
    # small state file between runs (so this works under watch/viddy):
    #   BASE  disk used when this run was first seen -> "written since HH:MM"
    #   T0/T1 two readings rotated every 2 min -> speed over the last 2-4 min
    #         (btrfs only updates "used" every ~30s, so shorter windows jump about)
    # Status only sees what happened while it was being run: if the backup started
    # earlier, "since" is when status first saw it, not the rsync start.
    USED_MB=$(df -BM --output=used "$REAL" | tail -1 | tr -dc 0-9)
    STATE="${XDG_RUNTIME_DIR:-/tmp}/backup-btrfs-status.$SET.$(id -u)"
    BASE_T=0 BASE_MB=0 T0=0 MB0=0 T1=0 MB1=0
    [ -r "$STATE" ] && read -r BASE_T BASE_MB T0 MB0 T1 MB1 < "$STATE"
    START=$(grep ' rsync start: ' "$LOG" 2>/dev/null | tail -1 | cut -d' ' -f1)
    START_T=$(date -d "$START" +%s 2>/dev/null || echo 0)
    # new run (or old/garbled state file): start counting from now
    if ! [ "${T1:-0}" -gt 0 ] 2>/dev/null || [ "$BASE_T" -lt "$START_T" ] || [ "$USED_MB" -lt "$BASE_MB" ]; then
      BASE_T=$NOW BASE_MB=$USED_MB T0=$NOW MB0=$USED_MB T1=$NOW MB1=$USED_MB
    fi
    RATE=""
    if [ "$NOW" -gt "$T0" ]; then
      RATE="   +$(( (USED_MB - MB0) / (NOW - T0) )) MB/s (last $((NOW - T0))s)"
    fi
    if [ $((NOW - T1)) -ge 120 ]; then T0=$T1 MB0=$MB1 T1=$NOW MB1=$USED_MB; fi
    echo "$BASE_T $BASE_MB $T0 $MB0 $T1 $MB1" > "$STATE" 2>/dev/null
    WROTE_MB=$((USED_MB - BASE_MB))
    WROTE_GB=$(awk -v mb="$WROTE_MB" 'BEGIN { printf "%.1f", mb / 1024 }')
    SINCE=$(date -d "@$BASE_T" +%H:%M)
    [ "$BASE_T" -le $((START_T + 60)) ] && SINCE="$SINCE, run start"
    if [ "$N_RUNNING" -gt 1 ]; then
      echo "  RUNNING now (together with: $(echo ${RUNNING_SETS/$SET /}))"
      echo "  disk written by ALL running sets: $(printf "%'d" "$WROTE_MB") MB = $WROTE_GB GB since $SINCE$RATE"
    else
      echo "  RUNNING now, written: $(printf "%'d" "$WROTE_MB") MB = $WROTE_GB GB since $SINCE$RATE"
    fi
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
  HINT=""; [ "$ROOT" = 0 ] && HINT="   (sudo for sizes)"
  echo "  ${#SNAPS[@]} snapshots   (browse: $REAL/btrfs/$SET/by-date/)$HINT"

  # names sort oldest -> newest; list newest first, only the newest $SHOW unless -a
  N=${#SNAPS[@]}
  [ "$SHOW" -gt 0 ] && [ "$N" -gt "$SHOW" ] && N=$SHOW
  for ((i = ${#SNAPS[@]} - 1; i >= ${#SNAPS[@]} - N; i--)); do
    d=${SNAPS[$i]}
    stamp="${d##*/$SET.}"                                  # 20261127T1654[_N]
    if [[ "$stamp" =~ ^([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})(_[0-9]+)?$ ]]; then
      m=("${BASH_REMATCH[@]}")
      name="${m[1]}-${m[2]}-${m[3]}_${m[4]}-${m[5]}${m[6]}"
      t=$(date -d "${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}" +%s)
      line=$(printf '    %-18s %s  %5s ago' "$name" "$(date -d "@$t" +%a)" "$(age $((NOW - t)))")
    else
      line=$(printf '    %-18s (unrecognised name)' "${d##*/}")
    fi
    if [ -n "$QGROUPS" ]; then
      read -r total excl < <(awk -v p="btrfs/$SET/snapshots/${d##*/}" '$1 == p {print $2, $3}' <<<"$QGROUPS")
      line=$(printf '%s   total %10s   excl %10s' "$line" "${total:-?}" "${excl:-?}")
    elif [ "$SIZES" = 1 ]; then
      excl=$(btrfs filesystem du -s "$d" 2>/dev/null | awk 'NR==2 {print $2}')
      line="$line   excl ${excl:-?}"
    fi
    echo "$line"
  done
  OLDER=$(( ${#SNAPS[@]} - N ))
  if [ "$OLDER" -gt 0 ]; then echo "    ... $OLDER older   (-a to list all)"; fi
done
