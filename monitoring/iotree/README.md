# iotree: live hierarchical disk I/O in the terminal

A single-file Python script (standard library only) that shows disk I/O as a tree of devices (disk -> partition -> LVM / loop), with per-device read/write history graphs, meters, free space and a usage bar.

[![iotree screenshot: per-device read/write meters, utilization and history graphs (click for full size)](iotree-screenshot.png)](iotree-screenshot.png)

**Demo video (13 s):**

<https://youtu.be/pgpZ6dXA4zg>

[![Watch the iotree demo on YouTube: per-device read/write meters, utilization and history graphs](iotree-demo-thumb.png)](https://youtu.be/pgpZ6dXA4zg)

## Run

```bash
./iotree                 # refresh every 1 second
./iotree 2               # refresh every 2 seconds
./iotree --graph         # start with the big detail graph open
./iotree --no-spark --no-bars
```

Needs Linux (reads `/proc/diskstats` and runs `lsblk`) and a terminal with curses and unicode.

## Keys

| Key | Action |
|---|---|
| `up` / `down`, `k` / `j` | select device |
| `s` | toggle per-device graphs |
| `b` | toggle meters |
| `g` | toggle big detail graph |
| `+` / `-` | change refresh interval |
| `l` | show / hide loop devices |
| `q` | quit |

## Install

```bash
install -m 755 iotree ~/.local/bin/iotree
```
