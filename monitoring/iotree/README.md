# iotree: hierarchical disk I/O in the terminal

A simple, handy disk I/O meter for your terminal.

- Shows disk I/O as a tree of devices (disks, partitions, volumes)
- Live read/write meters and history graphs
- Free space for each mounted device
- Disk utilization (Linux only)
- One Python script, standard library only, no extra packages
- Runs on Linux and macOS

Needs Python 3 (developed on 3.13). On Linux it also needs `lsblk` (part of util-linux).

[![iotree screenshot on Linux: per-device read/write meters, utilization and history graphs (click for full size)](iotree-screenshot.png)](iotree-screenshot.png)

**Demo video (13 s):**

[![Watch the iotree demo on YouTube](iotree-demo-thumb.png)](https://youtu.be/pgpZ6dXA4zg)

## Run

```bash
./iotree                   # refresh every second
./iotree 2                 # refresh every 2 seconds
./iotree --graph           # open the big detail graph
./iotree --hide-inactive   # show only busy devices
./iotree --no-spark        # start without the history graphs (also: --no-bars)
./iotree --ascii           # if bars look wrong (also: --safe, --density)
./iotree --glyph-test      # print the block characters to check your font
```

See `./iotree --help` for all options.

## Keys

| Key | Action |
|---|---|
| `up` / `down`, `k` / `j` | select device |
| `s` / `b` | toggle graphs / meters |
| `g` | toggle big detail graph |
| `a` | cycle glyphs |
| `i` | hide / show inactive devices |
| `l` | hide / show loop devices (Linux) |
| `+` / `-` | change refresh interval |
| `q`, `Esc`, `Ctrl-C` | quit |

## Test traffic

Run `iotree-traffic` in a second terminal to give the graphs something to show. It writes temporary scratch files and removes them afterwards.

```bash
./iotree-traffic                      # reads + writes for 60 s
./iotree-traffic 0                    # until Ctrl-C
./iotree-traffic --all                # every writable volume
./iotree-traffic --path /mnt/usb      # a specific disk (macOS: /Volumes/usb)
```

See `./iotree-traffic --help` for more options.

## Tests

`test-iotree.py` checks:

- `iotree`: rate calculations, the device tree of both platforms, meters, graphs and keys
- `iotree-traffic`: scratch files, cleanup on Ctrl-C and `kill`, exit status

It uses fake devices and a fake screen, so it never takes over your terminal and runs the same on Linux and macOS. It takes about five seconds, mostly for the traffic runs.

```bash
./test-iotree.py
```

## Install

```bash
install -m 755 iotree iotree-traffic ~/.local/bin/
```

Make sure `~/.local/bin` is on your `PATH`.
