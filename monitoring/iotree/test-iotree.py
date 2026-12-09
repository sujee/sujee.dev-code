#!/usr/bin/env python3
"""Self-test for iotree.

    ./test-iotree.py

Checks the rate calculations, the device trees of both platforms, the meters and graphs, and the keys,
against fake counters, a fake device list and a fake screen: it never takes over the terminal, and it
runs the same on Linux and macOS. One test also asks the real backend of this machine for its devices.
Exit status 0 = every test passed.
"""
import contextlib, copy, curses, errno, io, json, os, plistlib, shutil, signal, subprocess, sys, tempfile, threading, types, unittest
from collections import deque
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))

def write_file(path, data, mode='w'):
    with open(path, mode) as f: f.write(data)

def read_file(path):
    with open(path) as f: return f.read()

SCRIPT = os.path.join(HERE, 'iotree')

# iotree is a command without a .py suffix, so it is executed into a module instead of imported.
# Loading it only picks the backend of this platform; main() runs below on a fake screen.
iotree = types.ModuleType('iotree')
iotree.__file__ = SCRIPT
with open(SCRIPT, encoding='utf-8') as fh:
    exec(compile(fh.read(), SCRIPT, 'exec'), iotree.__dict__)

TRAFFIC = os.path.join(HERE, 'iotree-traffic')
traffic = types.ModuleType('iotree_traffic')
traffic.__file__ = TRAFFIC
with open(TRAFFIC, encoding='utf-8') as fh:
    exec(compile(fh.read(), TRAFFIC, 'exec'), traffic.__dict__)

# --- fakes ----------------------------------------------------------------------------------------------------

class FakeScreen:
    """Stands in for the curses window: records every character and its attributes instead of drawing."""

    def __init__(self, keys=(), size=(40, 200), fail=False):
        self.h, self.w = size
        self.fail = fail                                   # addnstr raises curses.error, as a real window can
        self.erase()
        # Two idle ticks come first: the first one lists the devices, the second one selects the first row.
        self.keys = [-1, -1] + [ord(k) if isinstance(k, str) else k for k in keys]

    def erase(self): self.grid = [[[' ', 0] for _ in range(self.w)] for _ in range(self.h)]
    def getmaxyx(self): return self.h, self.w
    def timeout(self, ms): pass
    def getch(self): return self.keys.pop(0) if self.keys else ord('q')     # after the scripted keys: quit
    def refresh(self): pass

    def addnstr(self, y, x, text, n, attr=0):
        if self.fail: raise curses.error('addnstr')
        for i, ch in enumerate(text[:n]):
            if 0 <= y < self.h and 0 <= x + i < self.w: self.grid[y][x + i] = [ch, attr]

    @property
    def lines(self): return [''.join(cell[0] for cell in row) for row in self.grid]
    def attr(self, y, x): return self.grid[y][x][1]

    def device(self, name):
        """The line drawn for device `name` (marker or blank, indent, name), or None if it is not on screen."""
        for line in self.lines:
            body = line[1:].lstrip(' ')
            if line[:1] in (' ', iotree.GLYPHS['sel']) and body.startswith(name) and body[len(name):len(name) + 1] == ' ':
                return line

    def selected(self):
        """Name of the device that carries the selection marker."""
        for line in self.lines:
            if line.startswith(iotree.GLYPHS['sel']): return line[1:].lstrip(' ').split()[0]

class FakeClock:
    """time.time() that moves forward one second on every call, so each loop of main() is one refresh."""

    def __init__(self): self.now = 1000.0
    def time(self): t = self.now; self.now += 1.0; return t

SECT = 2**20 // 512          # sectors that make a rate of 1 MB/s over a one-second refresh

def dev(name, typ='disk', children=(), **fields):
    """A device node as the backends build them."""
    return dict({'name': name, 'kname': name, 'type': typ, 'size': '1T', 'mountpoint': None, 'children': list(children)}, **fields)

TREE = [dev('sda', children=[dev('sda1', 'part', mountpoint='/', fsavail='500G', **{'fsuse%': '50%'})]),
        dev('sdb', size='2T', children=[dev('sdb1', 'part')]),
        dev('loop0', 'loop')]

ACTIVITY = {'sda': (3 * SECT, 7 * SECT, 200), 'sda1': (SECT, 0, 0), 'sdb': (0, 0, 0), 'loop0': (0, 0, 0)}   # sdb1 has no counters

class FakeBackend:
    """Counters that grow by the given amount on every stats() call (the calls are a second apart), so the
    rates are the same on every frame; and a device tree. tree() hands out copies because walk() annotates nodes."""
    loops = True
    util = True

    def __init__(self, activity=None, tree=None):
        self.activity, self.nodes, self.calls = ACTIVITY if activity is None else activity, tree or TREE, 0

    def stats(self):
        stats = {k: tuple(n * self.calls for n in change) for k, change in self.activity.items()}
        self.calls += 1
        return stats

    def tree(self): return copy.deepcopy(self.nodes)

def run_app(keys='', argv=(), size=(40, 200), backend=None):
    """Run main() on a fake screen; returns the screen with the last frame still on it."""
    screen = FakeScreen(keys, size)
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(iotree, 'BACKEND', backend or FakeBackend()))
        stack.enter_context(mock.patch.object(iotree, 'time', FakeClock()))
        stack.enter_context(mock.patch.object(sys, 'argv', ['iotree', *argv]))
        iotree.main(screen, 1.0)
    return screen

class NoTerminalTestCase(unittest.TestCase):
    """Base for tests that draw or run main(): the curses calls that need a terminal are replaced."""

    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.registered = []                                # (pair, foreground, background) passed to init_pair
        stack.enter_context(mock.patch.object(curses, 'COLORS', 256, create=True))
        stack.enter_context(mock.patch.object(curses, 'init_pair', new=lambda pair, fg, bg: self.registered.append((pair, fg, bg))))
        stack.enter_context(mock.patch.object(curses, 'color_pair', new=lambda pair: pair << 8))     # what the real one computes
        stack.enter_context(mock.patch.object(curses, 'curs_set', new=lambda visibility: None))
        stack.enter_context(mock.patch.object(curses, 'use_default_colors', new=lambda: None))
        iotree.init_colors()
        iotree.set_glyphs(0)

# --- helpers --------------------------------------------------------------------------------------------------

class Sizes(unittest.TestCase):
    def test_sizes_are_shortened_like_lsblk(self):
        for n, text in [(0, '0'), (1023, '1023'), (1024, '1K'), (1536, '1.5K'), (512 * 2**20, '512M'),
                        (500107862016, '465.8G'), (2 * 2**40, '2T'), (2**50, '1P'), (3 * 2**60, '3E')]:
            with self.subTest(n=n): self.assertEqual(iotree.human(n), text)

class Interval(unittest.TestCase):
    def test_the_interval_is_the_argument_that_is_not_a_flag(self):
        for argv, iv in [([], 1.0), (['2'], 2.0), (['0.5'], 0.5), (['2', '--graph'], 2.0), (['--graph', '2'], 2.0), (['--graph'], 1.0)]:
            with self.subTest(argv=argv): self.assertEqual(iotree.parse_interval(argv), iv)

    def test_an_unusable_interval_explains_itself(self):
        for bad in ['abc', '0', '-1', 'nan', 'inf']:
            with self.subTest(bad=bad), self.assertRaises(SystemExit) as raised:
                iotree.parse_interval([bad])
            self.assertIn(f"not '{bad}'", str(raised.exception))

class Glyphs(unittest.TestCase):
    def setUp(self): self.addCleanup(iotree.set_glyphs, 0)          # the tests below change the global mode

    def test_every_mode_has_ramps_long_enough_for_all_levels(self):
        for name, glyphs in iotree.GLYPH_MODES:
            with self.subTest(mode=name):
                self.assertEqual(set(glyphs), {'v', 'h', 'full', 'sel', 'mount', 'arrows'})
                self.assertEqual(len(glyphs['v']), 9)          # a blank and 8 heights
                self.assertGreaterEqual(len(glyphs['h']), 8)   # a blank and 7 partial widths

    def test_modes_cycle_and_wrap_around(self):
        for mode, name in enumerate(['full', 'safe', 'density', 'ascii']):
            iotree.set_glyphs(mode)
            self.assertIs(iotree.GLYPHS, dict(iotree.GLYPH_MODES)[name])
        iotree.set_glyphs(4); self.assertIs(iotree.GLYPHS, iotree.GLYPHS_FULL)       # the key 'a' after the last mode
        iotree.set_glyphs(-1); self.assertIs(iotree.GLYPHS, iotree.GLYPHS_ASCII)
        self.assertEqual(iotree.glyph_mode, 3)

    def test_safe_and_ascii_modes_keep_to_glyphs_every_font_has(self):
        self.assertLessEqual(set(''.join(iotree.GLYPHS_SAFE.values())), set(' ▄█▌▶↳↑/↓'))
        self.assertTrue(all(ord(c) < 128 for c in ''.join(iotree.GLYPHS_ASCII.values())))

class RepeatBug(unittest.TestCase):
    """Some curses builds draw a run of one character with the terminal's `rep` sequence, which breaks block glyphs."""

    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.dict(os.environ, {'TERM': 'xterm-ghostty'}))
        self.setupterm = stack.enter_context(mock.patch.object(curses, 'setupterm'))
        self.tigetstr = stack.enter_context(mock.patch.object(curses, 'tigetstr', return_value=b'\x1b[%p1%db'))
        self.tigetnum = stack.enter_context(mock.patch.object(curses, 'tigetnum', return_value=256))

    def test_terminals_with_rep_get_a_description_without_it(self):
        iotree.avoid_repeat_bug()
        self.assertEqual(os.environ['TERM'], 'xterm-256color')

    def test_other_terminals_keep_theirs(self):
        for rep, colors in [(b'\x1b[%p1%db', 8), (None, 256), (b'', 256)]:
            with self.subTest(rep=rep, colors=colors):
                self.tigetstr.return_value, self.tigetnum.return_value = rep, colors
                iotree.avoid_repeat_bug()
                self.assertEqual(os.environ['TERM'], 'xterm-ghostty')

    def test_an_unknown_terminal_is_left_for_curses_to_report(self):
        self.setupterm.side_effect = curses.error('terminfo entry not found')
        iotree.avoid_repeat_bug()
        self.assertEqual(os.environ['TERM'], 'xterm-ghostty')

# --- platform backends ----------------------------------------------------------------------------------------

# major minor name  reads read-merge sectors-read ms-reading  writes write-merge sectors-written ms-writing  in-progress ms-doing-io weighted-ms ...
DISKSTATS = ('   7       0 loop0 0 0 0 0 0 0 0 0 0 0 0\n'
             '   8       0 sda 26927 0 1384118 9614 30284 14541 1713328 26984 0 116860 36608 0 0 0 0 0 0\n'
             '   8       1 sda1 214 0 10740 290 12 0 24 2 0 292 292 0 0 0 0 0 0\n')

LSBLK = {'blockdevices': [
    {'name': 'sda', 'kname': 'sda', 'type': 'disk', 'size': '931.5G', 'mountpoint': None, 'children': [
        {'name': 'sda1', 'kname': 'sda1', 'type': 'part', 'size': '931.5G', 'mountpoint': '/', 'fsavail': '400.2G', 'fsuse%': '57%'}]},
    {'name': 'loop0', 'kname': 'loop0', 'type': 'loop', 'size': '4K', 'mountpoint': None}]}

class LinuxBackend(unittest.TestCase):
    def test_stats_reads_sectors_and_busy_time_from_proc_diskstats(self):
        with mock.patch('builtins.open', mock.mock_open(read_data=DISKSTATS)):
            self.assertEqual(iotree.Linux().stats(),
                             {'loop0': (0, 0, 0), 'sda': (1384118, 1713328, 116860), 'sda1': (10740, 24, 292)})

    def test_tree_parses_lsblk(self):
        with mock.patch('subprocess.check_output', return_value=json.dumps(LSBLK).encode()) as run:
            self.assertEqual(iotree.Linux().tree(), LSBLK['blockdevices'])
        self.assertEqual(run.call_args[0][0], ['lsblk', '-J', '-o', 'NAME,KNAME,TYPE,SIZE,MOUNTPOINT,FSAVAIL,FSUSE%'])

GB = 10**9

def apfs(name, size, used, mount=None, snapshots=()):
    """An APFS volume as diskutil lists it; snapshots are (BSD name, mount point) pairs mounted from it."""
    v = dict(DeviceIdentifier=name, Size=size, CapacityInUse=used,
             MountedSnapshots=[dict(SnapshotBSD=b, SnapshotMountPoint=m) for b, m in snapshots])
    if mount: v['MountPoint'] = mount
    return v

DISKUTIL = {'AllDisksAndPartitions': [
    {'DeviceIdentifier': 'disk0', 'Size': 256 * GB, 'Content': 'GUID_partition_scheme', 'Partitions': [
        {'DeviceIdentifier': 'disk0s1', 'Size': 500_000_000, 'Content': 'Apple_APFS_ISC'},
        {'DeviceIdentifier': 'disk0s2', 'Size': 250 * GB, 'Content': 'Apple_APFS'},
        {'DeviceIdentifier': 'disk0s3', 'Size': int(5.5 * GB), 'Content': 'Microsoft Basic Data', 'MountPoint': '/Volumes/SHARE'}]},
    {'DeviceIdentifier': 'disk1', 'Size': 500_000_000, 'Content': 'Apple_APFS_Container', 'Partitions': [],
     'APFSPhysicalStores': [{'DeviceIdentifier': 'disk0s1'}],
     'APFSVolumes': [
         apfs('disk1s1', 500_000_000, 6_000_000, mount='/System/Volumes/iSCPreboot',
              snapshots=[('disk1s1s1', '/System/Volumes/iSCPreboot/.Snapshot')]),
         apfs('disk1s1s1', 500_000_000, 6_000_000, mount='/System/Volumes/iSCPreboot/.Snapshot'),
         apfs('disk1s2', 500_000_000, 6_000_000)]},
    {'DeviceIdentifier': 'disk2', 'Size': 250 * GB, 'Content': 'Apple_APFS_Container', 'Partitions': [],
     'APFSPhysicalStores': [{'DeviceIdentifier': 'disk0s2'}],
     'APFSVolumes': [
         apfs('disk2s1', 250 * GB, int(12.5 * GB), snapshots=[('disk2s1s1', '/')]),      # sealed system volume: only its snapshot is mounted
         apfs('disk2s1s1', 250 * GB, int(12.5 * GB), mount='/'),
         apfs('disk2s2', 250 * GB, 125 * GB, mount='/System/Volumes/Data'),
         apfs('disk2s3', 250 * GB, int(2.5 * GB), mount='/System/Volumes/Preboot'),
         apfs('disk2s4', 250 * GB, 0)]},                                                # not mounted
    {'DeviceIdentifier': 'disk9', 'Size': GB, 'Content': 'Apple_APFS_Container', 'Partitions': [],
     'APFSPhysicalStores': [{'DeviceIdentifier': 'disk7s2'}],                            # store not listed: stays at the top
     'APFSVolumes': [apfs('disk9s1', GB, 0)]},
]}

GiB = 2**30
STATVFS = {'/': (4096, 250 * GB // 4096, 0, 100 * GiB // 4096),                     # f_frsize, f_blocks, f_bfree, f_bavail
           '/System/Volumes/Data': (4096, 250 * GB // 4096, 0, 200 * GiB // 4096),
           '/System/Volumes/iSCPreboot': (4096, 500_000_000 // 4096, 0, 200 * GiB // 4096),
           '/System/Volumes/iSCPreboot/.Snapshot': (4096, 500_000_000 // 4096, 0, 200 * GiB // 4096),
           '/Volumes/SHARE': (4096, 1_000_000, 250_000, 250_000)}

def statvfs(path):
    """statvfs() for the mounts above; any other mount point counts as gone."""
    try: frsize, blocks, bfree, bavail = STATVFS[path]
    except KeyError: raise OSError(2, 'No such file or directory', path) from None
    return types.SimpleNamespace(f_frsize=frsize, f_blocks=blocks, f_bfree=bfree, f_bavail=bavail)

def darwin_without_iokit():
    """A Darwin backend whose __init__ (the ctypes setup of IOKit) did not run: tree() and stats() don't need it."""
    return iotree.Darwin.__new__(iotree.Darwin)

def darwin_tree():
    with mock.patch('subprocess.check_output', return_value=plistlib.dumps(DISKUTIL)), \
         mock.patch.object(os, 'statvfs', new=statvfs):
        return darwin_without_iokit().tree()

def rows_of(tree, a=None, b=None, dt=1.0, show_loop=True):
    rows = []
    iotree.walk(tree, a or {}, b or {}, dt, 0, rows, show_loop)
    return rows

class DarwinBackend(unittest.TestCase):
    def test_stats_counts_whole_disks_and_apfs_volumes_in_sectors(self):
        disks = [('disk0', {'Statistics': {'Bytes (Read)': 512 * 1000 + 511, 'Bytes (Write)': 512 * 2500}}),
                 ('disk4', {'Statistics': {'Bytes (Read)': 100, 'Bytes (Write)': 200}}),
                 (None, {'Statistics': {'Bytes (Read)': 512}})]                     # no client disk: not a whole disk
        volumes = [(None, {'BSD Name': 'disk2s2', 'Statistics': {'Bytes read from block device': 512 * 7, 'Bytes written to block device': 512 * 3}}),
                   (None, {'Statistics': {'Bytes read from block device': 512}})]   # no BSD name: skipped
        listed = {b'IOBlockStorageDriver': disks, b'AppleAPFSVolume': volumes}
        backend = darwin_without_iokit()
        backend._each = lambda cls, fn: [fn(obj, props) for obj, props in listed[cls]]
        backend._media_name = lambda obj: obj
        self.assertEqual(backend.stats(), {'disk0': (1000, 2500, None), 'disk4': (0, 0, None), 'disk2s2': (7, 3, None)})

    def test_tree_hangs_containers_off_their_stores_and_volumes_off_containers(self):
        self.assertEqual([(r[0], r[1]['kname'], r[1]['type'], r[1]['mountpoint']) for r in rows_of(darwin_tree())], [
            (0, 'disk0', 'disk', None),
            (1, 'disk0s1', 'part', None),
            (2, 'disk1', 'apfs', None),
            (3, 'disk1s1', 'vol', '/System/Volumes/iSCPreboot'),
            (4, 'disk1s1s1', 'snap', '/System/Volumes/iSCPreboot/.Snapshot'),    # a snapshot mounted beside its volume
            (3, 'disk1s2', 'vol', None),
            (1, 'disk0s2', 'part', None),
            (2, 'disk2', 'apfs', None),
            (3, 'disk2s1', 'vol', '/'),                                         # unmounted, but its snapshot is: shown on the volume row
            (3, 'disk2s2', 'vol', '/System/Volumes/Data'),
            (3, 'disk2s3', 'vol', '/System/Volumes/Preboot'),
            (3, 'disk2s4', 'vol', None),
            (1, 'disk0s3', 'part', '/Volumes/SHARE'),
            (0, 'disk9', 'apfs', None),
            (1, 'disk9s1', 'vol', None)])

    def test_usage_shares_free_space_and_counts_each_volumes_own_data(self):
        nodes = {r[1]['kname']: r[1] for r in rows_of(darwin_tree())}
        self.assertEqual({k: (n['size'], n.get('fsavail'), n.get('fsuse%')) for k, n in nodes.items()}, {
            'disk0': ('238.4G', None, None),
            'disk0s1': ('476.8M', None, None),
            'disk0s2': ('232.8G', None, None),
            'disk0s3': ('5.1G', '976.6M', '75%'),            # not APFS: used blocks from statvfs, like lsblk
            'disk1': ('476.8M', None, None),
            'disk1s1': ('476.8M', '200G', '1%'),
            'disk1s1s1': ('476.8M', '200G', '1%'),
            'disk1s2': ('476.8M', None, None),
            'disk2': ('232.8G', None, None),
            'disk2s1': ('232.8G', '100G', '5%'),
            'disk2s2': ('232.8G', '200G', '50%'),
            'disk2s3': ('232.8G', None, None),               # mount point gone: no usage at all
            'disk2s4': ('232.8G', None, None),               # not mounted
            'disk9': ('953.7M', None, None),
            'disk9s1': ('953.7M', None, None)})

class LiveBackend(unittest.TestCase):
    def test_the_backend_of_this_machine_lists_devices(self):
        if isinstance(iotree.BACKEND, iotree.Linux) and not (os.path.exists('/proc/diskstats') and shutil.which('lsblk')):
            self.skipTest('needs /proc/diskstats and lsblk')
        stats = iotree.BACKEND.stats()
        rows = rows_of(iotree.BACKEND.tree(), stats, stats)
        self.assertTrue(rows)
        for _, node, _, _, _ in rows:
            self.assertIsInstance(node['name'], str)
            self.assertIsInstance(node['size'], str)
        for counters in stats.values(): self.assertEqual(len(counters), 3)

# --- from counters to rows ------------------------------------------------------------------------------------

class Rates(unittest.TestCase):
    def test_rates_are_the_counter_difference_over_the_refresh_interval(self):
        a = {'sda': (0, 0, 0), 'sda1': (0, 0, 0), 'sdb': (100, 200, 1000)}
        b = {'sda': (2048, 4096, 100), 'sda1': (2048, 4096, 100), 'sdb': (100, 200, 1000)}
        rows = rows_of(copy.deepcopy(TREE), a, b, dt=2.0, show_loop=False)
        self.assertEqual([(r[1]['kname'], r[2], r[3], r[4]) for r in rows],
                         [('sda', 0.5, 1.0, 5.0), ('sda1', 0.5, 1.0, 5.0), ('sdb', 0.0, 0.0, 0.0), ('sdb1', None, None, None)])

    def test_rows_are_indented_and_each_has_its_own_path(self):
        rows = rows_of(copy.deepcopy(TREE), show_loop=False)
        self.assertEqual([(r[0], r[1]['path']) for r in rows], [(0, '/sda'), (1, '/sda/sda1'), (0, '/sdb'), (1, '/sdb/sdb1')])
        raid = [dev('sda', children=[dev('md0', 'raid1')]), dev('sdb', children=[dev('md0', 'raid1')])]
        self.assertEqual([r[1]['path'] for r in rows_of(raid)], ['/sda', '/sda/md0', '/sdb', '/sdb/md0'])   # under each parent

    def test_loop_devices_are_listed_only_on_request(self):
        a, b = {'loop0': (0, 0, 0)}, {'loop0': (2048, 0, 50)}
        self.assertEqual([r[1]['kname'] for r in rows_of(copy.deepcopy(TREE), a, b, show_loop=False)], ['sda', 'sda1', 'sdb', 'sdb1'])
        loop = rows_of(copy.deepcopy(TREE), a, b)[-1]
        self.assertEqual((loop[1]['kname'], loop[2], loop[3], loop[4]), ('loop0', 1.0, 0.0, 5.0))

    def test_utilisation_is_a_percentage_from_0_to_100(self):
        for busy, pct in [(5000, 100.0), (250, 25.0), (-5000, 0.0)]:
            with self.subTest(busy=busy):
                rows = rows_of([dev('sda')], {'sda': (0, 0, 0)}, {'sda': (0, 0, busy)})
                self.assertEqual(rows[0][4], pct)

    def test_devices_without_a_busy_time_have_no_utilisation(self):          # the counters of macOS
        rows = rows_of([dev('sda')], {'sda': (0, 0, None)}, {'sda': (2048, 0, None)})
        self.assertEqual((rows[0][2], rows[0][3], rows[0][4]), (1.0, 0.0, None))

class Prune(unittest.TestCase):
    def rows_with_only(self, busy):
        quiet = {'sda': (0, 0, 0), 'sda1': (0, 0, 0), 'sdb': (0, 0, 0), 'sdb1': (0, 0, 0)}
        return rows_of(copy.deepcopy(TREE), quiet, dict(quiet, **busy), show_loop=False)

    def test_idle_devices_are_dropped_but_a_busy_device_keeps_its_parents(self):
        kept, parent = iotree.prune(self.rows_with_only({'sdb1': (3 * SECT, 0, 0)}), {}, 10)
        self.assertEqual([r[1]['kname'] for r in kept], ['sdb', 'sdb1'])
        self.assertIsNone(parent['/sda']); self.assertIsNone(parent['/sda/sda1']); self.assertIsNone(parent['/sdb'])
        self.assertEqual(parent['/sdb/sdb1'][1]['kname'], 'sdb')

    def test_recent_activity_counts_only_within_the_idle_window(self):
        rows = self.rows_with_only({})
        hist = {'sda1': deque([(5, 0), (0, 0), (0, 0)])}
        self.assertEqual(iotree.prune(rows, hist, 2)[0], [])
        self.assertEqual([r[1]['kname'] for r in iotree.prune(rows, hist, 3)[0]], ['sda', 'sda1'])

class Scale(unittest.TestCase):
    def test_the_scale_is_the_busiest_sample_inside_the_window(self):
        rows = [(0, {'kname': 'sda'}, 0, 0, 0), (0, {'kname': 'sdb'}, 0, 0, 0)]
        hist = {'sda': deque([(400, 50)] + [(1, 2)] * 20), 'sdb': deque([(30, 0)])}
        self.assertEqual(iotree.history_scale(rows, hist, 20), 30.0)       # the 400 is older than the window
        self.assertEqual(iotree.history_scale(rows, hist, 21), 400.0)
        self.assertEqual(iotree.history_scale(rows, {}, 20), 10.0)        # nothing to show: the floor

# --- colours and drawing --------------------------------------------------------------------------------------

class Colours(NoTerminalTestCase):
    def test_one_colour_pair_is_registered_per_palette_entry(self):
        self.assertEqual(iotree.pairs['len'], {'util': 12, 'read': 8, 'write': 8, 'used': 10})
        self.assertEqual(len(self.registered), 38)
        self.assertEqual(self.registered[0], (1, 46, -1))                 # numbered from 1, on the terminal's own background

    def test_the_colour_follows_how_full_the_bar_is(self):
        self.assertEqual(iotree.color('read', 0, 100), iotree.pairs[('read', 0)])
        self.assertEqual(iotree.color('read', 99, 100), iotree.pairs[('read', 7)])
        self.assertEqual(iotree.color('read', 500, 100), iotree.pairs[('read', 7)])   # never past the last entry

    def test_8_colour_terminals_get_the_basic_palette(self):
        self.registered.clear()
        with mock.patch.object(curses, 'COLORS', 8):
            iotree.init_colors()
        self.assertEqual(self.registered[0], (1, curses.COLOR_GREEN, -1))

class Drawing(NoTerminalTestCase):
    def test_put_stays_inside_the_window_and_tolerates_curses_errors(self):
        scr = FakeScreen(size=(5, 20))
        iotree.put(scr, 0, 18, 'abcdef')        # one column left before the corner that curses cannot write
        iotree.put(scr, 0, 19, 'x'); iotree.put(scr, 5, 0, 'x'); iotree.put(scr, -1, 0, 'x')
        self.assertEqual(scr.lines[0].rstrip(), ' ' * 18 + 'a')
        iotree.put(FakeScreen(fail=True), 0, 0, 'x')     # a curses.error is not passed on

    def test_meter_fills_from_the_left(self):
        scr = FakeScreen()
        iotree.meter(scr, 0, 0, 0.5, 'read', idle=False)
        self.assertEqual(scr.lines[0][:iotree.BW], '█' * 6 + '_' * 6)
        iotree.meter(scr, 1, 0, 6.5 / 12, 'read', idle=False)
        self.assertEqual(scr.lines[1][:iotree.BW], '█' * 6 + '▌' + '_' * 5)      # a partly filled column
        iotree.meter(scr, 2, 0, 1.5, 'read', idle=False)
        self.assertEqual(scr.lines[2][:iotree.BW], '█' * 12)                    # over full is still one bar
        iotree.meter(scr, 3, 0, -1, 'read', idle=False)
        self.assertEqual(scr.lines[3][:iotree.BW], '_' * 12)

    def test_meter_shows_a_sliver_for_any_value_and_dims_idle_devices(self):
        scr = FakeScreen()
        iotree.meter(scr, 0, 0, 1e-9, 'read', idle=True)
        self.assertEqual(scr.lines[0][:iotree.BW], '▏' + '_' * 11)
        self.assertTrue(scr.attr(0, 0) & curses.A_DIM)
        iotree.meter(scr, 1, 0, 1e-9, 'read', idle=False)
        self.assertEqual(scr.attr(1, 0), iotree.color('read', 0, iotree.BW))

    def test_the_used_bar_is_one_colour_over_its_whole_length(self):
        scr = FakeScreen()
        iotree.meter(scr, 0, 0, 0.5, 'used', idle=False, solid=True)
        self.assertEqual({scr.attr(0, x) for x in range(6)}, {iotree.color('used', 0.5 * (iotree.BW - 1), iotree.BW)})

    def test_timeline_puts_the_newest_sample_on_the_right_and_skips_zero(self):
        scr = FakeScreen()
        samples = deque([(80, 0), (40, 0), (0.04, 0), (1, 80)])
        iotree.timeline(scr, 0, 0, samples, 0, 'read', 80, 4)
        self.assertEqual(scr.lines[0][:4], '█▄_.')                                  # 80 = full, 40 = half, 1 = the lowest level
        iotree.timeline(scr, 1, 0, samples, 1, 'write', 80, 4)
        self.assertEqual(scr.lines[1][:4], '___█')
        iotree.timeline(scr, 2, 0, deque([(80, 0)]), 0, 'read', 80, 4)         # fewer samples than columns
        self.assertEqual(scr.lines[2][:4], '___█')

    def test_graph_labels_the_scale_and_builds_bars_from_the_bottom(self):
        scr = FakeScreen()
        iotree.graph(scr, 0, 0, 2, 3, [100, 50, 25], 'read', 'sda  READ MB/s', 100)
        self.assertEqual([line.rstrip() for line in scr.lines[:3]], ['sda  READ MB/s', '    100 █', '      0 ██▄'])
        iotree.graph(scr, 4, 0, 2, 3, [50], 'read', 'title', 100)                # fewer samples than columns
        self.assertEqual(scr.lines[6].rstrip(), '      0 __█')

# --- the application ------------------------------------------------------------------------------------------

class App(NoTerminalTestCase):
    def test_it_shows_each_device_with_its_rates(self):
        scr = run_app()
        lines = scr.lines
        sda, sda1, sdb, sdb1 = (scr.device(n) for n in ('sda', 'sda1', 'sdb', 'sdb1'))
        for text in ('3.0', '7.0', '20%'): self.assertIn(text, sda)             # read, write, utilisation
        for text in ('1.0', '500G', '50%'): self.assertIn(text, sda1)          # rate, free space, used
        self.assertNotIn('0.0', sdb1); self.assertEqual(sdb1.count('-'), 4)   # no counters: dashes, not a misleading 0
        self.assertIn(iotree.GLYPHS['mount'] + '/', lines[lines.index(sda1) + 1])
        self.assertIsNone(scr.device('loop0'))
        self.assertTrue(scr.attr(lines.index(sdb), 1) & curses.A_DIM)          # a device without I/O is dim
        self.assertFalse(scr.attr(lines.index(sda), 1) & curses.A_DIM)

    def test_without_utilisation_the_column_and_its_meter_are_left_out(self):
        class NoUtil(FakeBackend):
            util = False
            loops = False
        with_util, without = run_app(), run_app(backend=NoUtil())
        self.assertIn('UTIL', with_util.lines[0]); self.assertNotIn('UTIL', without.lines[0])
        self.assertIn('20%', with_util.device('sda')); self.assertNotIn('20%', without.device('sda'))
        self.assertIn('WRITE MB/s', without.lines[0])
        # the graphs move left into the space of the column
        self.assertLess(without.lines[0].index('HISTORY'), with_util.lines[0].index('HISTORY'))
        self.assertEqual(without.selected(), 'sda')
        self.assertNotIn('loops', without.lines[-1])

    def test_without_utilisation_the_layout_needs_less_width(self):
        class NoUtil(FakeBackend): util = False
        self.assertIn('bars:auto-off', run_app(size=(40, 148)).lines[-1])
        self.assertIn('bars:on', run_app(size=(40, 148), backend=NoUtil()).lines[-1])

    def test_the_arrow_keys_move_the_selection(self):
        for keys, name in [('', 'sda'), ('jj', 'sdb'), ('jjk', 'sda1'), ('kk', 'sda'),
                           ([curses.KEY_DOWN], 'sda1'), ([curses.KEY_UP], 'sda')]:
            with self.subTest(keys=keys): self.assertEqual(run_app(keys).selected(), name)

    def test_keys_toggle_the_view(self):
        for text in ('1.0s +/-', 'graphs:on', 'bars:on', 'glyphs:full', 'detail:off', 'inactive:shown', 'loops:off'):
            self.assertIn(text, run_app().lines[-1])
        for keys, text in [('b', 'bars:off'), ('bb', 'bars:on'), ('s', 'graphs:off'), ('a', 'glyphs:safe'),
                           ('aaa', 'glyphs:ascii'), ('+', '1.5s'), ('+++', '2.5s'), ('+' * 20, '10.0s'),
                           ('-' * 9, '0.5s'), ('g', 'detail:on'), ('i', 'inactive:hidden'), ('l', 'loops:on')]:
            with self.subTest(keys=keys): self.assertIn(text, run_app(keys).lines[-1])

    def test_bars_graphs_and_glyphs_change_what_is_drawn(self):
        self.assertIn('██', run_app().device('sda'))
        self.assertNotIn('██', run_app('b').device('sda'))                     # meters off
        self.assertTrue(run_app('s').device('sda1').rstrip().endswith('/'))    # graphs off: the mount point moves up a line
        self.assertIn('#', run_app('aaa').device('sda'))                        # ASCII glyphs

    def test_hiding_inactive_devices_keeps_the_busy_ones_and_their_parents(self):
        quiet = {'sda': (0, 0, 0), 'sda1': (0, 0, 0), 'sdb': (0, 0, 0)}
        scr = run_app('i', backend=FakeBackend(dict(quiet, sdb1=(3 * SECT, 0, 0))))
        self.assertEqual([n for n in ('sda', 'sda1', 'sdb', 'sdb1') if scr.device(n)], ['sdb', 'sdb1'])
        scr = run_app(argv=['--hide-inactive'], backend=FakeBackend(quiet))
        self.assertIn('No disk activity in the last 10 seconds', scr.lines[1])

    def test_a_failed_device_listing_is_reported_and_the_app_carries_on(self):
        for error, text in [(subprocess.CalledProcessError(1, 'lsblk', stderr=b'lsblk: cannot open\n  sda\n'), 'lsblk: cannot open sda'),
                            (OSError('diskutil not found'), 'OSError: diskutil not found')]:
            with self.subTest(text=text):
                backend = FakeBackend()
                backend.tree = mock.Mock(side_effect=error)
                self.assertIn(f'Cannot list devices: {text} ', run_app(backend=backend).lines[1])

    def test_narrow_windows_drop_the_meters_then_the_graphs(self):
        self.assertIn('bars:auto-off', run_app(size=(40, 148)).lines[-1])
        self.assertIn('graphs:too narrow', run_app(size=(40, 100)).lines[-1])

    def test_the_detail_graph_shows_the_selected_device(self):
        lines = run_app('jg').lines
        self.assertTrue(any(line.startswith('sda1  READ MB/s   (scale 0-') for line in lines))
        self.assertTrue(any(line.startswith('sda1  WRITE MB/s') for line in lines))
        self.assertTrue(any(line.startswith('sda  READ MB/s') for line in run_app(argv=['--graph']).lines))

    def test_flags_set_the_starting_view(self):
        for flag, text in [('--no-bars', 'bars:off'), ('--no-spark', 'graphs:off'), ('--hide-inactive', 'inactive:hidden'),
                           ('--safe', 'glyphs:safe'), ('--density', 'glyphs:density'), ('--ascii', 'glyphs:ascii'),
                           ('--graph', 'detail:on')]:
            with self.subTest(flag=flag): self.assertIn(text, run_app(argv=[flag]).lines[-1])

    def test_loop_devices_are_listed_on_request(self):
        self.assertIsNone(run_app().device('loop0'))
        self.assertIsNotNone(run_app('l').device('loop0'))

# --- the command ----------------------------------------------------------------------------------------------

class CommandLine(unittest.TestCase):
    def run_iotree(self, *args):
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True)

    def test_help_and_the_glyph_test_print_and_exit_cleanly(self):
        for flag, text in [('--help', 'iotree [interval]'), ('--glyph-test', 'Block Elements coverage')]:
            with self.subTest(flag=flag):
                done = self.run_iotree(flag)
                self.assertEqual((done.returncode, text in done.stdout), (0, True))

    def test_an_unusable_interval_exits_with_status_1_and_a_message(self):
        for bad in ['abc', '0', 'nan']:
            with self.subTest(bad=bad):
                done = self.run_iotree(bad)
                self.assertEqual((done.returncode, f"not '{bad}'" in done.stderr), (1, True))

# --- iotree: more of the application ---------------------------------------------------------------------------

class MoreApp(NoTerminalTestCase):
    def test_the_selection_stays_on_the_same_device_when_rows_above_it_disappear(self):
        busy = {'sda': (0, 0, 0), 'sda1': (0, 0, 0), 'sdb': (0, 0, 0), 'sdb1': (3 * SECT, 0, 0)}
        self.assertEqual(run_app('jjj', backend=FakeBackend(busy)).selected(), 'sdb1')
        self.assertEqual(run_app('jjji', backend=FakeBackend(busy)).selected(), 'sdb1')     # sda, sda1 and sdb1's neighbours hidden

    def test_the_selection_stops_at_the_first_and_last_row(self):
        self.assertEqual(run_app('k' * 5).selected(), 'sda')
        self.assertEqual(run_app('j' * 20).selected(), 'sdb1')

    def test_a_tiny_window_does_not_crash(self):
        for size in [(3, 20), (1, 10), (40, 12)]:
            with self.subTest(size=size): run_app('jgsba', size=size)

    def test_drawing_errors_do_not_stop_the_app(self):
        screen = FakeScreen(size=(40, 200), fail=True)
        with mock.patch.object(iotree, 'BACKEND', FakeBackend()), mock.patch.object(iotree, 'time', FakeClock()), \
             mock.patch.object(sys, 'argv', ['iotree']):
            iotree.main(screen, 1.0)

    def test_every_glyph_mode_draws_a_frame(self):
        for mode in range(4):
            with self.subTest(mode=mode): self.assertIsNotNone(run_app('a' * mode, argv=['--graph']).device('sda'))

# --- iotree-traffic ---------------------------------------------------------------------------------------------

class TrafficHelpers(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='test-iotree-')
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_a_directory_gets_a_new_scratch_file_inside_it(self):
        path = traffic.scratch_path(self.dir, False)
        self.assertEqual(os.path.dirname(path), self.dir)
        self.assertTrue(os.path.basename(path).startswith('iotree-traffic-'))

    def test_an_existing_file_needs_force(self):
        path = os.path.join(self.dir, 'keep.bin')
        write_file(path, 'precious')
        with self.assertRaises(FileExistsError): traffic.scratch_path(path, False)
        self.assertEqual(traffic.scratch_path(path, True), path)
        self.assertEqual(read_file(path), 'precious')              # choosing the path never touches it
        new = os.path.join(self.dir, 'new.bin')
        self.assertEqual(traffic.scratch_path(new, False), new)

    def test_without_a_path_the_scratch_file_is_a_temporary_file(self):
        path = traffic.scratch_path(None, False)
        self.addCleanup(os.remove, path)
        self.assertTrue(os.path.exists(path))

    def test_fsync_reports_an_unsupported_filesystem_but_raises_real_errors(self):
        for code in (errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS):
            with self.subTest(code=code), mock.patch.object(os, 'fsync', side_effect=OSError(code, 'x')):
                self.assertFalse(traffic.sync(0))
        with mock.patch.object(os, 'fsync', return_value=None): self.assertTrue(traffic.sync(0))
        with mock.patch.object(os, 'fsync', side_effect=OSError(errno.EIO, 'Input/output error')), self.assertRaises(OSError):
            traffic.sync(0)

    def test_volumes_skip_hidden_links_non_mounts_and_repeats_and_report_unwritable_ones(self):
        found = ['/media/a', '/media/.hidden', '/media/link', '/media/plain', '/media/again', '/media/ro']
        real = {'/media/again': '/media/a'}
        with mock.patch.object(sys, 'platform', 'linux'), \
             mock.patch('glob.glob', side_effect=lambda pattern: found if pattern == '/media/*' else []), \
             mock.patch.object(os.path, 'islink', new=lambda p: p == '/media/link'), \
             mock.patch.object(os.path, 'ismount', new=lambda p: p != '/media/plain'), \
             mock.patch.object(os.path, 'realpath', new=lambda p: real.get(p, p)), \
             mock.patch.object(os, 'access', new=lambda p, mode: p != '/media/ro'):
            self.assertEqual(traffic.discover_volumes(), (['/media/a'], ['/media/ro']))

    def working_set(self, chunks=2, chunk=4096):
        path = os.path.join(self.dir, 'set.bin')
        buf = os.urandom(chunk)
        write_file(path, buf * chunks, 'wb')
        return path, buf, chunk * chunks

    def one_pass(self, call):
        stop, done = threading.Event(), {'w': 0, 'r': 0, 'bad': 0}
        with mock.patch.object(traffic.time, 'sleep', new=lambda s: stop.set()):
            call(stop, done)
        return done

    def test_the_writer_writes_one_chunk_per_pass_and_the_reader_reads_it(self):
        path, buf, size = self.working_set()
        done = self.one_pass(lambda stop, done: traffic.writer(path, size, buf, True, stop, done))
        self.assertEqual((done['w'], done['r']), (len(buf), 0))
        done = self.one_pass(lambda stop, done: traffic.reader(path, size, len(buf), buf, stop, done, True))
        self.assertEqual((done['r'], done['bad']), (len(buf), 0))

    def test_verify_counts_data_that_differs_from_what_was_written(self):
        path, buf, size = self.working_set()
        with open(path, 'r+b') as f: f.write(b'\0' * 16)                 # damage the first chunk
        done = self.one_pass(lambda stop, done: traffic.reader(path, size, len(buf), buf, stop, done, True))
        self.assertEqual(done['bad'], 1)
        done = self.one_pass(lambda stop, done: traffic.reader(path, size, len(buf), buf, stop, done, False))
        self.assertEqual(done['bad'], 0)                                 # not checked without --verify

    def test_read_back_writes_then_reads_the_same_chunk(self):
        path, buf, size = self.working_set()
        done = self.one_pass(lambda stop, done: traffic.readback(path, size, len(buf), buf, True, stop, done, True))
        self.assertEqual((done['w'], done['r'], done['bad']), (len(buf), len(buf), 0))

    def test_the_loops_close_their_files_when_they_fail(self):
        path, buf, size = self.working_set()
        with mock.patch.object(traffic, 'sync', side_effect=OSError(errno.EIO, 'Input/output error')), \
             mock.patch.object(os, 'close', wraps=os.close) as closed, self.assertRaises(OSError):
            traffic.readback(path, size, len(buf), buf, True, threading.Event(), {'w': 0, 'r': 0, 'bad': 0})
        self.assertTrue(closed.called)

class TrafficCommand(unittest.TestCase):
    """The command itself, run as a separate process so that its signals and exit status are the real ones."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='test-iotree-')
        self.addCleanup(shutil.rmtree, self.dir, True)

    def run_traffic(self, *args, timeout=60):
        return subprocess.run([sys.executable, TRAFFIC, *args], capture_output=True, text=True, timeout=timeout)

    def test_a_short_run_cleans_up_and_exits_0(self):
        done = self.run_traffic('0.3', '--mb', '8', '--chunk', '1', '--path', self.dir)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('8 MB per target', done.stdout)
        self.assertEqual(os.listdir(self.dir), [])

    def test_the_working_set_is_rounded_up_to_whole_chunks(self):
        done = self.run_traffic('0.3', '--mb', '10', '--chunk', '4', '--verify', '--path', self.dir)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('12 MB per target', done.stdout)
        self.assertIn('0 read mismatches', done.stdout)                 # the last chunk is whole, not cut short

    def test_every_mode_runs(self):
        for flag in ['--read-back', '--read-only', '--write-only', '--no-fsync']:
            with self.subTest(flag=flag):
                done = self.run_traffic('0.3', '--mb', '4', '--chunk', '1', flag, '--path', self.dir)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(os.listdir(self.dir), [])

    def test_an_existing_file_is_refused_and_left_alone_without_force(self):
        path = os.path.join(self.dir, 'keep.bin')
        write_file(path, 'precious')
        done = self.run_traffic('0.3', '--path', path)
        self.assertEqual(done.returncode, 1)
        self.assertIn('already exists', done.stderr)
        self.assertEqual(read_file(path), 'precious')

    def test_force_overwrites_an_existing_file_and_deletes_it_at_the_end(self):
        path = os.path.join(self.dir, 'old.bin')
        write_file(path, 'old')
        done = self.run_traffic('0.3', '--mb', '4', '--chunk', '1', '--force', '--path', path)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(os.path.exists(path))

    def test_an_unusable_chunk_is_a_usage_error(self):
        for bad in ['0', '-1']:
            with self.subTest(bad=bad):
                done = self.run_traffic('--chunk', bad)
                self.assertEqual(done.returncode, 2)
                self.assertIn('--chunk must be at least 1', done.stderr)

    def test_a_target_that_cannot_be_written_fails_the_run_but_the_others_still_run(self):
        missing = os.path.join(self.dir, 'no-such-dir', 'x.bin')
        done = self.run_traffic('0.3', '--mb', '4', '--chunk', '1', '--path', missing, '--path', self.dir)
        self.assertEqual(done.returncode, 1)
        self.assertIn('skipping', done.stderr)
        self.assertIn('1 target(s)', done.stdout)

    def test_the_same_target_twice_is_used_once(self):
        done = self.run_traffic('0.3', '--mb', '4', '--chunk', '1', '--path', self.dir, '--path', self.dir + '/')
        self.assertIn('1 target(s)', done.stdout)

    def test_terminating_and_interrupting_remove_the_scratch_files(self):
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            with self.subTest(signal=sig.name):
                env = dict(os.environ, PYTHONUNBUFFERED='1')
                proc = subprocess.Popen([sys.executable, TRAFFIC, '0', '--mb', '4', '--chunk', '1', '--path', self.dir],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
                try:
                    self.assertIn('target(s)', proc.stdout.readline())       # the files exist and the threads run
                    self.assertEqual(len(os.listdir(self.dir)), 1)
                    proc.send_signal(sig)
                    out, err = proc.communicate(timeout=30)
                finally:
                    if proc.poll() is None: proc.kill()
                self.assertEqual((proc.returncode, os.listdir(self.dir)), (0, []), err)
                self.assertIn('iotree-traffic: done', out)

class TrafficExitStatus(unittest.TestCase):
    """main() in this process, with the signal handlers and the thread hook left alone, and the I/O replaced."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='test-iotree-')
        self.addCleanup(shutil.rmtree, self.dir, True)
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(signal, 'signal'))
        stack.enter_context(mock.patch.object(threading, 'excepthook', threading.excepthook))
        self.out, self.err = io.StringIO(), io.StringIO()
        stack.enter_context(contextlib.redirect_stdout(self.out))
        stack.enter_context(contextlib.redirect_stderr(self.err))

    def run_main(self, *args, path=None):
        with mock.patch.object(sys, 'argv', ['iotree-traffic', '0.3', '--mb', '2', '--chunk', '1', '--path', path or self.dir, *args]):
            with self.assertRaises(SystemExit) as raised:
                traffic.main()
        return raised.exception.code

    def test_an_io_error_in_a_thread_makes_the_status_1_and_is_reported(self):
        def failing(*args): raise OSError(errno.EIO, 'Input/output error')
        with mock.patch.object(traffic, 'writer', failing):
            self.assertEqual(self.run_main('--write-only'), 1)
        self.assertIn('I/O thread failed: [Errno 5] Input/output error', self.err.getvalue())
        self.assertEqual(os.listdir(self.dir), [])                       # and the scratch file is still removed

    def test_read_mismatches_make_the_status_1(self):
        def corrupt(path, size, chunk, buf, stop, done, verify=False): done['bad'] += 1
        with mock.patch.object(traffic, 'reader', corrupt):
            self.assertEqual(self.run_main('--read-only', '--verify'), 1)
        self.assertIn('1 read mismatches', self.out.getvalue())

    def test_a_clean_run_does_not_exit_with_a_status(self):
        with mock.patch.object(sys, 'argv', ['iotree-traffic', '0.3', '--mb', '2', '--chunk', '1', '--path', self.dir]):
            traffic.main()                                                # returns normally: status 0
        self.assertIn('iotree-traffic: done', self.out.getvalue())

    def test_no_usable_target_is_an_error(self):
        self.assertEqual(self.run_main(path=os.path.join(self.dir, 'missing', 'x.bin')), 'iotree-traffic: no writable targets')

if __name__ == '__main__':
    unittest.main()
