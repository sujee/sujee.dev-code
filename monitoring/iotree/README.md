# iotree: live hierarchical disk I/O in the terminal

Shows disk I/O as a tree of devices, with read/write meters, history graphs and free space. Single Python script, standard library only, for Linux and macOS.

[![iotree screenshot: per-device read/write meters, utilization and history graphs (click for full size)](iotree-screenshot.png)](iotree-screenshot.png)

**Demo video (13 s):**

[![Watch the iotree demo on YouTube](iotree-demo-thumb.png)](https://youtu.be/pgpZ6dXA4zg)

## Run

```bash
./iotree                   # refresh every second
./iotree 2                 # refresh every 2 seconds
./iotree --graph           # open the big detail graph
./iotree --hide-inactive   # show only busy devices
./iotree --ascii           # if bars look wrong (also: --safe, --density)
```

UTIL is not available on macOS and shows `-`.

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
| `q` | quit |

## Test traffic

Run `iotree-traffic` in a second terminal to give the graphs something to show. It writes temporary scratch files and removes them afterwards.

```bash
./iotree-traffic                      # reads + writes for 60 s
./iotree-traffic 0                    # until Ctrl-C
./iotree-traffic --all                # every writable volume
./iotree-traffic --path /Volumes/usb  # a specific volume
```

See `./iotree-traffic --help` for more options.

## Install

```bash
install -m 755 iotree ~/.local/bin/iotree
```
