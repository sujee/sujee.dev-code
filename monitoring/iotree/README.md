# iotree: live hierarchical disk I/O in the terminal

A single-file Python script (standard library only) that shows disk I/O as a tree of devices (disk -> partition -> LVM / loop on Linux; disk -> partition -> APFS container -> volume on macOS), with per-device read/write history graphs, meters, free space and a usage bar.

The history graphs and the READ/WRITE meters share one MB/s scale across all devices (shown in the `HISTORY` header), so bars are directly comparable between disks; the exact READ/WRITE values are printed numerically next to the meters.

[![iotree screenshot: per-device read/write meters, utilization and history graphs (click for full size)](iotree-screenshot.png)](iotree-screenshot.png)

**Demo video (13 s):**

<https://youtu.be/pgpZ6dXA4zg>

[![Watch the iotree demo on YouTube: per-device read/write meters, utilization and history graphs](iotree-demo-thumb.png)](https://youtu.be/pgpZ6dXA4zg)

## Run

```bash
./iotree                 # refresh every 1 second
./iotree 2               # refresh every 2 seconds
./iotree --graph         # start with the big detail graph open
./iotree --hide-inactive # start with inactive devices hidden
./iotree --full          # full 8-level height bars (needs block glyphs)
./iotree --density       # left-block density bars
./iotree --ascii         # ASCII bars (always works)
./iotree --glyph-test    # show which block glyphs your font is missing
./iotree --no-spark --no-bars
```

Runs on Linux and macOS. Needs Python 3 and a terminal with curses and unicode.

- **Linux**: reads `/proc/diskstats` and runs `lsblk` (util-linux).
- **macOS**: reads IOKit counters directly (standard library only, no extra packages) and runs `diskutil`. Utilization is shown for whole disks only, because APFS volumes report bytes read and written but not busy time. A device with no counters (for example a non-APFS partition) shows `-`.

## Fonts

The full height bars use the eighth-block glyphs (U+2581–U+2587). Some terminal fonts only include the half/full blocks (`▄ █ ▌`) and draw the rest as diamonds. The default `safe` mode uses only those, so it still shows bar heights without diamonds; press `a` to cycle modes. Run `./iotree --glyph-test` to see which glyphs your font is missing. Menlo and SF Mono (both ship with macOS) have full coverage.

## Test traffic

`iotree-traffic` generates synthetic disk I/O so the meters and graphs have something to show. Run it in a second terminal:

```bash
./iotree-traffic                 # 60 s: concurrent reads + writes (best for meters)
./iotree-traffic 120             # 2 minutes
./iotree-traffic 0               # until Ctrl-C
./iotree-traffic --mb 256        # larger working set
./iotree-traffic --read-back     # sequential write -> fsync -> read-back instead of concurrent
./iotree-traffic --verify        # check that read data matches what was written
./iotree-traffic --read-only     # reads only (page cache bypassed)
./iotree-traffic --write-only    # writes only
./iotree-traffic --all           # system volume + every writable mounted volume
./iotree-traffic --path /Volumes/a --path /Volumes/b   # several specific volumes
./iotree-traffic --path /Volumes/usb   # scratch file inside that directory
```

It only touches its own fixed-size scratch files (rewritten in place, removed at the end); it never overwrites an existing file unless `--force` is given. `--all` skips volumes the current user cannot write to (for example an external APFS volume the terminal has no permission to access) and reports them.

## Keys

| Key | Action |
|---|---|
| `up` / `down`, `k` / `j` | select device |
| `s` | toggle per-device graphs |
| `b` | toggle meters |
| `a` | cycle glyphs: safe (default) → full → density → ascii |
| `g` | toggle big detail graph |
| `i` | hide / show inactive devices (no I/O for 10 seconds; the parents of an active device stay listed) |
| `+` / `-` | change refresh interval |
| `l` | show / hide loop devices (Linux only) |
| `q` | quit |

## Install

```bash
install -m 755 iotree ~/.local/bin/iotree
```
