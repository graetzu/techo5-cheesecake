#!/usr/bin/env python3
"""Take an Echo Dot with Clock (5th gen, cheesecake), fresh from the box or already rooted, to TECHO5
Linux in one run.

    python3 tools/install-cheesecake.py --serial <serial> --dry-run
    python3 tools/install-cheesecake.py --serial <serial> --name Kitchen

Adapted from install-cannoli.py: cheesecake is cannoli's clock variant, the same MT8519 SoC, the same
partitions and the same Wi-Fi/Bluetooth chip, so this installer is cannoli's whole, minus what cheesecake
does not need. The biggest difference is rooting itself: firebreak's cannoli route targets one build
(8349) and takes a one-way eFuse-burning upgrade to it from an older one; firebreak's cheesecake route
(`firebreak unlock --device cheesecake`) instead roots whichever of its six listed builds a unit already
runs, as it stands, so this installer has none of cannoli's upgrade, eFuse or BL2 logic. firebreak also
does its own backup of the unit during unlock (<data>/firebreak-backups/cheesecake-<serial>: boot_a,
boot_b, uboot_a, uboot_b, misc, system_a, each checked against the unit's own hash), which this installer
reads directly rather than repeating.

Cheesecake's root/unlock route and this installer are both new (2026-12): run on a small number of units
so far, where cannoli's install-cannoli.py has run on many. Keep firebreak's backup.

What it does, stopping at the first thing not right:

  1. finds the unit and what it runs: stock Fire OS, rooted Fire OS (slot A) or TWRP (slot B)
  2. unlocks it with `firebreak unlock --device cheesecake` if it is not rooted yet (`--firebreak`)
  3. reads firebreak's own backup of the unit (boot_a, boot_b, uboot_a, uboot_b) and pulls the Wi-Fi and
     Bluetooth driver and firmware from the rooted unit itself, into backups/<serial>/m0/
  4. builds slot B's image from that (tools/linux/build-cheesecake-image.py)
  5. asks for the name, Wi-Fi and Home Assistant key as install-dot.py does
  6. writes boot_b from Fire OS, read back, and unpacks the root filesystem onto userdata (--rescue-only
     for no root filesystem: slot B stays the rescue environment, which has Wi-Fi, SSH and, with
     --hwfixup, the speaker and microphones, but no echod yet: no cheesecake board exists in TECHO5's
     echod)
  7. has the unit powered on into slot B (Volume-Up held) and waits on its USB console for a healthy boot

--dry-run does 1, 3, 4 and 5 and writes nothing to the unit (firebreak's command is printed, not run).
Linux, Windows and macOS; Python 3 and adb.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from techo5lib import (CONSOLE_TECHO5, Adb, Console, adb_devices, ask, ask_name, ask_wifi, check_gift,  # noqa: E402
                       default_dir, download_checked, fail, hash_file, interactive, need,
                       new_api_key, note, repo_root, run_main, step, valid_api_key, write_private)
from techo5lib import wifi_conf as techo5_wifi_conf  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FIREBREAK_GUIDE = 'https://github.com/Gamer92000/firebreak/blob/main/docs/cheesecake.md'
PRODUCT = 'cheesecake'

# ---------------------------------------------------------------------------------------------- the unit

# The unit's Wi-Fi and Bluetooth, as build-cheesecake-image.py takes them: identical to cannoli's, read
# from the device and from its own live kernel log by hand, 2026-12-17 (same MT7663 chip and driver).
MODULES = ('compat', 'cfg80211', 'mac80211', 'wlan_mt76x3_sdio_prealloc', 'wlan_mt76x3_sdio', 'btmtksdio')
FIRMWARE = ('WIFI_RAM_CODE_MT7663.bin', 'mt7663_patch_e2_hdr.bin', 'EEPROM_MT7663.bin', 'TxPwrLimit_MT76x3.dat',
            'wifi.cfg', 'regulatory.db', 'bt.cfg')
FIRMWARE_DIRS = ('/vendor/firmware', '/system/vendor/firmware', '/system/etc/firmware')
MODULE_DIRS = ('/system/lib/modules', '/vendor/lib/modules')

# Where TECHO5 keeps its state on userdata, as on the other Dots.
STORE = '/data/techo5-store/techo5'
LINUX_DIR = '/data/techo5-linux'
STATE = '/data/misc/echolocal'
END = 'T5-END'
SPARE = 16 << 20
RAM_STAGE = '/dev/techo5-stage'
MIN_PART = 2 << 20
FIRSTRUN_MARKER_DEFAULT = '/data/techo5-store/techo5/.firstrun'

SLOT_DONE = r'''umask 022
S=$1
WANT=$2
BB=$3
for f in sbin/init bin/busybox.static etc/techo5/boot.sh usr/local/bin/echod; do
	[ -e $S/slots/a/$f ] || { echo "slot a has no /$f"; exit 1; }
done
[ -L $S/slots/a/bin/sh ] || { echo "slot a has no /bin/sh link: its symlinks were not made"; exit 1; }
HAVE=$(($($BB find $S/slots/a | $BB wc -l) - 1))
[ "$HAVE" -ge "$WANT" ] || { echo "slot a has $HAVE of the tarball's $WANT paths"; exit 1; }
: > $S/.techo5-store
echo good > $S/slots/a.state
echo a > $S/active
echo "0 install" > $S/tries
rm -f $S/rescue
sync
echo "slot a: $(cat $S/slots/a/etc/techo5-release)"
'''


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The Dot installer's wake words, mDNS lookup and slot unpacking, shared rather than copied.
dot = _load('install_dot', os.path.join(HERE, 'install-dot.py'))


def parse_props(text):
    return dict(re.findall(r'^([\w.]+)=(.*)$', text, re.M))


def fit_image(data):
    """A FIT cut out of a whole UBI volume or raw backup file, at its own length rounded up to 4 KiB."""
    if data[:4] != b'\xd0\x0d\xfe\xed':
        return None
    total = int.from_bytes(data[4:8], 'big')
    return data[:total + (-total % 4096)]


def is_techo5_fit(data):
    """Whether a slot-B FIT is one this installer built: its ramdisk is ours (init-cheesecake's
    techo5-release line), not TWRP's."""
    import lzma
    img = _load('cheesecake_image', os.path.join(HERE, 'linux', 'build-cheesecake-image.py'))
    try:
        rd = img.Fdt(data).get('/images/ramdisk-1', 'data')
        return b'techo5-cheesecake' in lzma.decompress(rd)
    except Exception:
        return False


class Unit:
    """The unit over adb, as root: every read that decides something ends with a marker the check
    requires (adb shell's exit status cannot be trusted, and it can cut a tail)."""

    def __init__(self, adb, stage):
        self.adb, self.stage = adb, stage
        self.bb = stage + '/busybox'

    def sh(self, command):
        return self.adb.sh(command)

    def checked(self, command, what):
        out = self.adb.sh('%s; echo %s' % (command, END))
        if not out.endswith(END):
            fail('no complete answer from the unit for %s (%r)' % (what, out[-200:]))
        return out[:-len(END)].strip()

    def props(self):
        keys = ('ro.product.device', 'ro.build.product', 'ro.build.display.id', 'ro.build.version.number',
                'ro.build.version.name', 'ro.build.version.incremental', 'ro.build.fingerprint', 'ro.boot.slot_suffix')
        return parse_props(self.checked('for p in %s; do echo "$p=$(getprop $p)"; done' % ' '.join(keys), 'its build props'))

    def setup_busybox(self, busybox):
        self.sh('mkdir -p %s' % self.stage)
        self.adb.push(busybox, self.bb)
        self.sh('chmod 755 %s' % self.bb)
        if self.sha256(self.bb) != hash_file(busybox):
            fail('the busybox pushed to the unit does not match %s' % busybox)

    def sha256(self, path, length=None):
        if length is None:
            out = self.checked('%s sha256sum %s' % (self.bb, path), 'the hash of ' + path)
        else:
            out = self.checked('%s head -c %d %s | %s sha256sum' % (self.bb, length, path, self.bb), 'the hash of ' + path)
        h = out.split()[0] if out else ''
        if not re.fullmatch(r'[0-9a-f]{64}', h):
            fail('no hash of %s from the unit (%r)' % (path, out))
        return h

    def volumes(self):
        text = self.checked('for d in /sys/class/ubi/ubi0_*; do [ -e $d/name ] && '
                            'echo "${d##*/} $(cat $d/name) $(cat $d/data_bytes)"; done', 'its UBI volumes')
        out = []
        for line in text.splitlines():
            m = re.fullmatch(r'ubi0_(\d+) (\S+) (\d+)', line.strip())
            if m:
                out.append((int(m.group(1)), m.group(2), int(m.group(3))))
        return sorted(out)

    def find_file(self, name, dirs):
        return self.checked('for d in %s; do [ -f $d/%s ] && { echo $d/%s; break; }; done' % (' '.join(dirs), name, name), name)


def copy_checked(adb, command, out, want, size, what):
    """A raw read from the unit into out, kept only when its length and sha256 are the unit's."""
    tmp = out + '.partial'
    if adb.exec_out_to_file(command, tmp) != 0:
        fail('reading %s failed. %s' % (what, dot.CABLE))
    got_size, got = os.path.getsize(tmp), hash_file(tmp)
    if (size is not None and got_size != size) or got != want:
        os.remove(tmp)
        fail('the copy of %s does not match the unit (%d bytes, sha256 %s; the unit says %s bytes, %s). %s'
             % (what, got_size, got, size, want, dot.CABLE))
    os.replace(tmp, out)


def pull_modules_and_firmware(unit, m0):
    """The unit's own Wi-Fi and Bluetooth driver and firmware, into m0/modules/ and m0/firmware/: a
    file already there and the same is kept. Returns the count pulled."""
    pulled = 0
    for sub, names, dirs, ext in (('modules', MODULES, MODULE_DIRS, '.ko'), ('firmware', FIRMWARE, FIRMWARE_DIRS, '')):
        os.makedirs(os.path.join(m0, sub), exist_ok=True)
        for base in names:
            src = unit.find_file(base + ext, dirs)
            if not src:
                note('%s is not on the unit (%s)' % (base + ext, ', '.join(dirs)))
                continue
            out = os.path.join(m0, sub, base + ext)
            want = unit.sha256(src)
            if os.path.exists(out) and hash_file(out) == want:
                continue
            copy_checked(unit.adb, 'cat ' + src, out, want, None, src)
            pulled += 1
    note('drivers and firmware: %d modules, %d firmware files (%d pulled now)' % (
        len(os.listdir(os.path.join(m0, 'modules'))), len(os.listdir(os.path.join(m0, 'firmware'))), pulled))


# ---------------------------------------------------------------------------------------------- firebreak

# No release of firebreak on PyPI has the cheesecake route: the commit on Gamer92000/firebreak that
# roots an Echo Dot with Clock with nothing to build.
FIREBREAK_PIN = 'git+https://github.com/Gamer92000/firebreak'


def firebreak_cache():
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    else:
        base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    return os.path.join(base, 'firebreak')


def firebreak_backups():
    """<data>/firebreak-backups, where firebreak keeps cheesecake-<serial>/ (firebreak's own backup.py
    data_dir): ~/.local/share on Linux and macOS, %LOCALAPPDATA% on Windows."""
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    else:
        base = os.environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share')
    return os.path.join(base, 'firebreak-backups')


def firebreak_cmd(checkout, *args):
    if checkout:
        return ['uv', 'run', '--project', checkout, 'firebreak'] + list(args)
    return ['uvx', '--from', FIREBREAK_PIN, 'firebreak'] + list(args)


def on_wsl():
    try:
        with open('/proc/version') as f:
            return 'microsoft' in f.read().lower()
    except OSError:
        return False


def run_firebreak(a, args, dry_run, serial=None):
    """Runs firebreak on this terminal, its output shown as it goes. In a dry run the command is
    printed, not run. See install-cannoli.py's run_firebreak for why: a pseudo-terminal, SIGINT ignored
    around it, output shown with a '   | ' prefix."""
    cmd = firebreak_cmd(a.firebreak, *args)
    env = dict(os.environ, ANDROID_SERIAL=serial) if serial else None
    note('firebreak: ' + ('ANDROID_SERIAL=%s ' % serial if serial else '')
         + ' '.join('"%s"' % c if ' ' in c else c for c in cmd))
    if dry_run:
        return 0, ''
    if on_wsl():
        note("this runs in WSL, where firebreak's preloader catch has not worked: the BL2 USB window is "
             'shorter than usbipd passes it on. Run the installer from a Windows Python if it does not catch.')
    sys.stdout.flush()
    try:
        import pty
        usable = sys.stdin.isatty() and sys.stdout.isatty()
    except ImportError:
        usable = False
    if not usable:
        p, sigint = _start(cmd, a.firebreak or None, env=env)
        try:
            code = p.wait()
        finally:
            signal.signal(signal.SIGINT, sigint)
    else:
        code, _ = _firebreak_on_pty(cmd, a.firebreak or None, pty, env=env)
    if code != 0:
        fail('firebreak %s stopped (exit %d); its output is above. Nothing more was written by this installer.'
             % (args[0], code))
    return code, None


def _start(cmd, cwd, **kw):
    sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
    if os.name == 'posix':
        kw['preexec_fn'] = lambda: signal.signal(signal.SIGINT, signal.SIG_DFL)
    try:
        return subprocess.Popen(cmd, cwd=cwd, **kw), sigint
    except BaseException:
        signal.signal(signal.SIGINT, sigint)
        raise


class Prefixed:
    """firebreak's output as shown: each line after '   | ', a line redrawn after a carriage return
    (its countdown) too, UTF-8 split between reads put back together."""

    def __init__(self):
        import codecs
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')
        self.start, self.cr = True, False

    def feed(self, data):
        out = []
        for ch in self.decoder.decode(data):
            if self.cr:
                self.cr = False
                if ch == '\n':
                    out.append('\n')
                    self.start = True
                    continue
                out.append('\r')
                self.start = True
            if ch == '\r':
                self.cr = True
                continue
            if self.start:
                out.append('   | ')
                self.start = False
            out.append(ch)
            if ch == '\n':
                self.start = True
        return ''.join(out)


def _firebreak_on_pty(cmd, cwd, pty, env=None):
    import select
    master, slave = pty.openpty()
    try:
        import fcntl
        import termios
        fcntl.ioctl(slave, termios.TIOCSWINSZ, fcntl.ioctl(sys.stdout.fileno(), termios.TIOCGWINSZ, b'\0' * 8))
    except (ImportError, OSError):
        pass
    try:
        p, sigint = _start(cmd, cwd, stdout=slave, stderr=slave, env=env)
    except BaseException:
        os.close(master)
        raise
    finally:
        os.close(slave)
    kept, shown, done = [], Prefixed(), False
    try:
        while True:
            try:
                if not select.select([master], [], [], 0 if done else 0.2)[0]:
                    if done:
                        break
                    done = p.poll() is not None
                    continue
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            kept.append(chunk)
            sys.stdout.write(shown.feed(chunk))
            sys.stdout.flush()
    finally:
        try:
            while p.poll() is None:
                try:
                    if select.select([master], [], [], 0.2)[0]:
                        kept.append(os.read(master, 4096))
                except OSError:
                    time.sleep(0.2)
            p.wait()
        finally:
            os.close(master)
            signal.signal(signal.SIGINT, sigint)
    return p.returncode, b''.join(kept).decode('utf-8', 'replace').replace('\r\n', '\n')


def check_cheesecake(serial, props):
    if PRODUCT not in (props.get('ro.product.device', ''), props.get('ro.build.product', '')):
        fail('%s is %r, not an Echo Dot with Clock (cheesecake); nothing more was written'
             % (serial, props.get('ro.product.device')))


def classify(adb_state, uid):
    if adb_state == 'recovery':
        return 'twrp'
    if adb_state != 'device':
        return 'none'
    return 'rooted' if uid == '0' else 'stock'


def root_shell(adb):
    if adb.sh('id -u') != '0':
        adb.root()
    return adb.sh('id -u') == '0'


def wait_state(adb, states, seconds, what):
    end = time.time() + seconds
    said = time.time()
    while time.time() < end:
        if adb.state() in states:
            return adb.state()
        time.sleep(3)
        if time.time() - said >= 30:
            note('still waiting for %s' % what)
            said = time.time()
    fail('timed out after %d s waiting for %s' % (seconds, what))


def to_fireos(adb):
    if adb.state() == 'device':
        return
    adb.reboot()
    note('rebooting into Fire OS (slot A)')
    gone = time.time() + 60
    while adb.state() == 'recovery' and time.time() < gone:
        time.sleep(2)
    wait_state(adb, ('device',), 240, 'Fire OS on adb')
    adb.root()


def write_boot_b(unit, image):
    """An image into boot_b from Fire OS with ubiupdatevol, pushed through memory (RAM_STAGE) and read
    back by sha256."""
    vols = dict((nm, (n, b)) for n, nm, b in unit.volumes())
    if 'boot_b' not in vols:
        fail('the unit has no boot_b volume')
    n, room = vols['boot_b']
    size = os.path.getsize(image)
    if size > room:
        fail('%s is %d bytes; boot_b holds %d' % (image, size, room))
    want = hash_file(image)
    unit.checked('rm -rf %s && mkdir -m 700 %s' % (RAM_STAGE, RAM_STAGE), 'a folder in memory')
    free = unit.checked("%s df -Pk %s | %s tail -n 1 | %s awk '{print $4}'" % (unit.bb, RAM_STAGE, unit.bb, unit.bb),
                        'free memory')
    if not free.isdigit():
        fail('could not read the room in %s (%r); nothing written' % (RAM_STAGE, free))
    if int(free) * 1024 < size + (4 << 20):
        unit.sh('rm -rf %s' % RAM_STAGE)
        fail('%s has %d KB free, too little for the %d-byte image; nothing written' % (RAM_STAGE, int(free), size))
    remote = RAM_STAGE + '/boot_b.img'
    sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        unit.adb.push(image, remote)
        if unit.sha256(remote) != want:
            fail('the image pushed to the unit differs; nothing written')
        unit.checked('$(command -v ubiupdatevol || echo /vendor/bin/ubiupdatevol) /dev/ubi0_%d %s'
                     % (n, remote), 'ubiupdatevol')
        back = unit.sha256('/dev/ubi0_%d' % n, size)
    finally:
        unit.sh('rm -rf %s' % RAM_STAGE)
        signal.signal(signal.SIGINT, sigint)
    if back != want:
        fail('boot_b reads back %s, not %s. Do not boot slot B; run the installer again (firebreak keeps '
             "the unit's TWRP backup to put boot_b back with)." % (back, want))
    note('written and read back, sha256 %s' % want)


def userdata_free(unit):
    free = unit.checked("%s df -Pk /data | %s tail -n 1 | %s awk '{print $4}'" % (unit.bb, unit.bb, unit.bb), 'free space')
    if not free.isdigit():
        fail('could not read the free space on userdata (%r)' % free)
    return int(free) * 1024


def unpack_rootfs(unit, rootfs, stage):
    """The root filesystem into the store's slot a, as install-cannoli.py's (no splitting here: a
    cheesecake rootfs does not exist yet, so this is exercised by --rescue-only for now)."""
    import tarfile
    names, size = set(), 0
    with tarfile.open(rootfs, 'r:gz') as t:
        for m in t:
            n = m.name[2:] if m.name.startswith('./') else m.name
            n = n.rstrip('/')
            if n and n != '.':
                names.add(n)
                if m.isfile():
                    size += m.size
    S = STORE
    unit.checked('umask 022 && mkdir -p %s/slots && echo bad > %s/slots/a.state && sync && rm -rf %s/slots/a %s/slots/a.old '
                 '%s/incoming-*.tar.gz && mkdir %s/slots/a' % ((S,) * 6), 'the slot')
    slot = size + 4096 * len(names)
    free = userdata_free(unit)
    if free - slot - SPARE < MIN_PART:
        fail('userdata has %d MB free; the slot needs about %d MB and %d MB besides. Nothing of the root '
             'filesystem was written.' % (free >> 20, slot >> 20, (SPARE + MIN_PART) >> 20))
    remote = S + '/incoming-000.tar.gz'
    unit.adb.push(rootfs, remote)
    got = unit.sha256(remote)
    if got != hash_file(rootfs):
        unit.sh('rm -f %s' % remote)
        fail('the root filesystem arrived as %s, not %s (cut short over USB). %s' % (got, hash_file(rootfs), dot.CABLE))
    out = unit.checked('umask 022 && %s tar xzf %s -C %s/slots/a 2>%s/tar.err; echo "rc=$?"; %s head -c 2000 %s/tar.err; '
                       'rm -f %s %s/tar.err' % (unit.bb, remote, S, stage, unit.bb, stage, remote, stage), 'tar')
    if not out.startswith('rc=0'):
        fail('unpacking the root filesystem failed (%s). boot_b is written; run the installer again.' % out)
    script = os.path.join(os.path.dirname(rootfs), 'techo5-cheesecake-slot.sh')
    with open(script, 'w', newline='\n') as f:
        f.write(SLOT_DONE)
    unit.adb.push(script, stage + '/slot-done.sh')
    os.remove(script)
    result = unit.sh('sh %s/slot-done.sh %s %d %s 2>&1' % (stage, S, len(names), unit.bb))
    if not result.startswith('slot a: '):
        fail('the root filesystem is not whole in slot a: %s\nboot_b is written; run the installer again.' % result)
    note(result)


def identity(a, adb, root):
    """The Wi-Fi network and the Home Assistant name and key, as install-dot.py has them."""
    if a.for_someone_else:
        note('gift install: no Wi-Fi network, name or Home Assistant key is asked for or written')
        return None, None, None, None, None
    wifi_conf = None
    saved = adb.sh('sed -n "s/^[ \\t]*ssid=//p" /data/misc/wifi/wpa_supplicant.conf 2>/dev/null | head -1')
    own_wifi = adb.sh('test -s %s/wifi.conf && echo yes' % LINUX_DIR) == 'yes'
    if saved and not own_wifi and not a.wifi_ssid and interactive():
        if input('   Fire OS has the Wi-Fi network %s saved. Join it? [Y/n]: ' % saved).strip().lower() in ('n', 'no'):
            saved = ''
    if a.wifi_ssid or (not saved and not own_wifi):
        ssid = a.wifi_ssid
        if not ssid:
            if not interactive():
                fail('%s has no saved Wi-Fi network: pass --wifi, or --for-someone-else' % a.serial)
            ssid = ask('Wi-Fi network name')
        if a.wifi_passphrase_file:
            with open(a.wifi_passphrase_file, encoding='utf-8-sig') as f:
                wifi_conf = techo5_wifi_conf(ssid, f.read().rstrip('\r\n'))
        else:
            wifi_conf = ask_wifi(ssid)
        note("will join '%s'" % ssid)
    elif own_wifi:
        note('Wi-Fi network set on the unit before; keeping it')
    else:
        note('saved Wi-Fi network %s (the one Fire OS saved)' % saved)
    have_name = adb.sh('cat %s/name 2>/dev/null' % STATE)
    have_key = adb.sh('cat %s/psk 2>/dev/null' % STATE)
    key_file = a.key_file or os.path.join(root, 'home-assistant.key')
    name, psk = None, None
    if have_name and valid_api_key(have_key):
        note("keeping '%s' and its key: Home Assistant sees the same device" % have_name)
        if not os.path.exists(key_file):
            write_private(key_file, have_key)
        shown = (have_name, have_key)
    else:
        name = ask_name(a.name, 'Echo Dot 5 Clock')
        if os.path.exists(key_file):
            with open(key_file) as f:
                psk = f.read().strip()
            if not valid_api_key(psk):
                fail('the key in %s is not 32 bytes of base64' % key_file)
        else:
            psk = new_api_key()
            write_private(key_file, psk)
            note('new key written to %s' % key_file)
        note("will provision '%s'" % name)
        shown = (name, psk)
    return wifi_conf, name, psk, shown, key_file


def push_text_file(adb, tmp, text, remote, mode='600'):
    local = os.path.join(tmp, os.path.basename(remote))
    if os.path.lexists(local):
        os.remove(local)
    fd = os.open(local, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        adb.push(local, remote)
    finally:
        try:
            os.remove(local)
        except FileNotFoundError:
            pass
    adb.sh('chmod %s %s' % (mode, remote))


def run_tool(cmd, what):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = r.stdout.decode('utf-8', 'replace').strip()
    for line in out.splitlines():
        if line.strip() and not line.startswith(('write it', '  adb', 'then power', 'copy it', '  cmd', '  ssh')):
            note(line)
    if r.returncode != 0:
        fail('building %s failed' % what)


def fetch_models(work, wake_words):
    models = os.path.join(work, 'models')
    os.makedirs(models, exist_ok=True)
    words = [w.strip() for w in wake_words.split(',') if w.strip()]
    for w in words:
        if '%s.tflite' % w not in dot.MODEL_SHA256:
            fail("no wake word model '%s' is pinned" % w)
        tf, js = os.path.join(models, w + '.tflite'), os.path.join(models, w + '.json')
        if w in dot.EXTRA_MODELS:
            path, phrase = dot.EXTRA_MODELS[w]
            download_checked('%s/%s' % (dot.EXTRA_MODELS_REPO, path), tf, dot.MODEL_SHA256[w + '.tflite'])
            if not os.path.exists(js):
                with open(js, 'w') as f:
                    json.dump({'wake_word': phrase, 'model': w + '.tflite', 'trained_languages': ['en']}, f, indent=2)
        else:
            for ext, out in (('json', js), ('tflite', tf)):
                download_checked('%s/%s.%s' % (dot.MODELS_REPO, w, ext), out, dot.MODEL_SHA256['%s.%s' % (w, ext)])
    note('wake word models: %s' % ', '.join(words))
    return models


def wait_healthy(a, shown, key_file, with_rootfs):
    """The unit on its USB console, as install-cannoli.py's wait_healthy: no root filesystem exists for
    cheesecake yet, so 'healthy' here means the rescue environment up with Wi-Fi."""
    console = Console(a.serial, CONSOLE_TECHO5)
    query = ('echo slot=$(cat /run/techo5/slot 2>/dev/null); echo release=$(cat /etc/techo5-release 2>/dev/null); '
             'echo echod=$(pidof echod); '
             "echo ip=$(ip -4 addr show wlan0 2>/dev/null | sed -n 's/.*inet \\([0-9.]*\\).*/\\1/p' | head -1)")
    start, said, kv = time.time(), '', {}
    while time.time() < start + 15 * 60:
        out = console.run(query, 8)
        if out:
            kv = dict(re.findall(r'^(\w+)=(.*)$', out, re.M))
            now = '%s, slot %s, address %s, echod %s' % (kv.get('release'), kv.get('slot') or 'none',
                                                         kv.get('ip') or 'none yet', 'running' if kv.get('echod') else 'not running')
            if now != said:
                note(now)
                said = now
            if kv.get('ip') and (kv.get('slot') or not with_rootfs):
                break
        time.sleep(5)
    ip = (kv.get('ip') or '').strip()
    print()
    if shown:
        print("Home Assistant will discover '%s' as an ESPHome device, once echod exists for cheesecake. When "
              "it asks for the encryption key, paste:\n\n    %s\n\n(also saved in %s)\n" % (shown[0], shown[1], key_file))
    if ip:
        print('Done: %s runs the TECHO5 rescue environment from slot B at %s (SSH with your key).' % (a.serial, ip))
        print("No cheesecake board exists in TECHO5's echod yet, so this is as far as it goes: Wi-Fi, SSH, and, "
              "with --hwfixup, the speaker and microphones over ALSA by hand.")
    elif kv:
        print('%s booted slot B but never reached Wi-Fi (%s).' % (a.serial, kv))
        sys.exit(1)
    else:
        print("This PC never saw the unit's USB console. Check that it was powered on with Volume-Up held "
              '(the console comes up within a minute).')
        sys.exit(1)


# ---------------------------------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--serial', help="the unit's USB serial (adb devices)")
    ap.add_argument('--firebreak', default=os.environ.get('FIREBREAK') or os.path.join(os.path.dirname(repo_root()), 'firebreak'),
                    help='a firebreak checkout with the cheesecake route (default ../firebreak; uvx from main when missing)')
    ap.add_argument('--rootfs', help='a cheesecake root filesystem tarball (built with build-dot-rootfs.py --board cheesecake)')
    ap.add_argument('--rescue-only', action='store_true', default=False,
                    help='no root filesystem: slot B stays the rescue environment (also the default when --rootfs is omitted)')
    ap.add_argument('--hwfixup', help='cheesecake_hwfixup.ko (default build/cheesecake-hwfixup/cheesecake_hwfixup.ko)')
    ap.add_argument('--hwfixup-args', default='',
                    help="parameters baked into the ramdisk for cheesecake_hwfixup.ko (supports '|' node alternatives)")
    ap.add_argument('--no-bluetooth', action='store_true', help='leave out Bluetooth drivers from the image (Wi-Fi only)')
    ap.add_argument('--name', help='the name Home Assistant shows (asked for when missing)')
    ap.add_argument('--key-file', help='where the Home Assistant key is kept (default backups/<serial>/home-assistant.key)')
    ap.add_argument('--wifi', '--wifi-ssid', dest='wifi_ssid', help="a Wi-Fi network instead of the one Fire OS saved")
    ap.add_argument('--wifi-passphrase-file', help='a file holding the --wifi passphrase')
    ap.add_argument('--ssh-key', help='an SSH public key allowed to log in as root')
    ap.add_argument('--wake-words', default='okay_nabu,hey_jarvis,hey_mycroft,alexa,' + ','.join(dot.EXTRA_MODELS))
    ap.add_argument('--for-someone-else', action='store_true', help='a gift install: no Wi-Fi, name or key is asked for')
    ap.add_argument('--dry-run', action='store_true', help='checks, backups and builds; write nothing to the unit')
    ap.add_argument('--backups', default=default_dir('TECHO5_BACKUPS', 'backups'))
    ap.add_argument('--work', default=default_dir('TECHO5_WORK', 'build'))
    ap.add_argument('--inputs', default=os.environ.get('TECHO5_INPUTS') or os.path.join(repo_root(), 'inputs'))
    ap.add_argument('--adb', default='adb')
    a = ap.parse_args()
    check_gift(a, **{'--name': a.name, '--wifi': a.wifi_ssid, '--wifi-passphrase-file': a.wifi_passphrase_file,
                     '--key-file': a.key_file, '--ssh-key': a.ssh_key})
    need(a.adb, 'install the Android platform tools (adb)')
    if not os.path.isdir(a.firebreak or ''):
        a.firebreak = None
    ssh_key = None
    if a.ssh_key:
        with open(os.path.expanduser(a.ssh_key)) as f:
            ssh_key = f.read().strip()
        if not ssh_key.startswith(('ssh-', 'ecdsa-', 'sk-')) or len(ssh_key.split()) < 2:
            fail('%s does not look like an SSH public key' % a.ssh_key)
    if a.name is not None:
        a.name = ask_name(a.name, '')
    busybox = os.path.join(a.inputs, 'busybox.static')
    if not os.path.exists(busybox):
        fail('no %s (tools/fetch-inputs.py in techo5): the unit\'s own shell has no sha256sum or head -c' % busybox)
    if a.rootfs and a.rescue_only:
        fail('--rootfs and --rescue-only do not go together')

    # ---------------------------------------------------------------------------------------- 1
    if not a.serial:
        units = [u for u in adb_devices(a.adb) if u[1] in ('device', 'recovery', 'unauthorized', 'offline')]
        if len(units) != 1:
            fail('pass --serial: %s' % ('no unit is on adb. Run `uv run firebreak unlock --device cheesecake` in a '
                                        'firebreak checkout first (it needs no adb), or pass --serial <serial>.'
                                        if not units else 'several are: ' + ', '.join(u[0] for u in units)))
        a.serial = units[0][0]
    adb = Adb(a.serial, a.adb)
    step('device %s' % a.serial)
    adb_state = adb.state()
    listed = dict((u[0], u[1]) for u in adb_devices(a.adb)).get(a.serial, '')
    locked = adb_state not in ('device', 'recovery') and listed in ('unauthorized', 'offline')
    if locked:
        note('adb lists it as %s: stock Fire OS, whose adb takes no key without a screen to accept it.' % listed)
    elif adb_state not in ('device', 'recovery'):
        unlock = firebreak_cmd(a.firebreak, 'unlock', '--device', PRODUCT)
        fail('adb does not see %s (state %r). With D+, D- and GND soldered to USB (plugged into a port on the '
             'computer rather than a hub) and the 15 V adapter in, a rooted unit shows on adb, and most stock '
             'ones do. Run firebreak\'s unlock yourself, which needs no adb:\n   ANDROID_SERIAL=%s %s\n'
             'Once it finishes rooting Fire OS in slot A, run this installer again. Nothing was written.'
             % (a.serial, adb_state, a.serial, ' '.join('"%s"' % c if ' ' in c else c for c in unlock)))
    twrp = adb_state == 'recovery'
    stage = '/tmp/techo5' if twrp else '/data/local/tmp/techo5'
    unit = Unit(adb, stage)
    if locked:
        state = 'stock'
    else:
        if not twrp:
            root_shell(adb)
        uid = adb.sh('id -u')
        state = classify(adb_state, uid)
        if not twrp:
            props = unit.props()
            check_cheesecake(a.serial, props)
    note({'stock': 'stock Fire OS, not rooted (setup mode)', 'rooted': 'rooted Fire OS in slot A (firebreak)',
          'twrp': 'TWRP in slot B'}[state])

    # ---------------------------------------------------------------------------------------- 2
    if state in ('stock', 'twrp'):
        step('unlock with firebreak')
        run_firebreak(a, ['unlock', '--device', PRODUCT], a.dry_run, serial=a.serial)
        if a.dry_run:
            print('\nDry run: the unit is not rooted yet, so its volumes cannot be read for the backup and '
                  'the build. Nothing was written.')
            return
        to_fireos(adb)
        unit = Unit(adb, '/data/local/tmp/techo5')
        if not root_shell(adb):
            fail('Fire OS came up without root adb: slot A is not firebreak\'s rooted Fire OS. Run '
                 '`firebreak unlock --device cheesecake`, then this again.')
        props = unit.props()
        check_cheesecake(a.serial, props)
        state = 'rooted'
    if props.get('ro.boot.slot_suffix') not in ('_a', ''):
        fail('Fire OS runs from slot %r; slot B is written from slot A' % props.get('ro.boot.slot_suffix'))
    unit.setup_busybox(busybox)

    # ---------------------------------------------------------------------------------------- 3
    root = os.path.join(a.backups, a.serial)
    m0 = os.path.join(root, 'm0')
    os.makedirs(m0, exist_ok=True)
    step("firebreak's backup and this unit's drivers")
    fb_backup = os.path.join(firebreak_backups(), '%s-%s' % (PRODUCT, a.serial))
    with open(os.path.join(fb_backup, 'backup.json')) as f:
        manifest = json.load(f)
    if manifest.get('product') != PRODUCT or manifest.get('serial') != a.serial:
        fail('%s is for %s %s, not this %s %s' % (fb_backup, manifest.get('product'), manifest.get('serial'),
                                                   PRODUCT, a.serial))
    files = {}
    for name in ('boot_a', 'boot_b', 'uboot_a', 'uboot_b'):
        path = os.path.join(fb_backup, name + '.bin')
        vol = manifest['volumes'].get(name, {})
        if not os.path.exists(path) or hash_file(path) != vol.get('sha256'):
            fail("%s is missing or does not match firebreak's own backup.json; run "
                 '`firebreak unlock --device cheesecake` again first' % path)
        files[name] = path
    note("firebreak's backup: %s" % fb_backup)
    pull_modules_and_firmware(unit, m0)

    # ---------------------------------------------------------------------------------------- 4
    step("this unit's slot-B image")
    builds = os.path.join(root, 'builds')
    os.makedirs(builds, exist_ok=True)
    image = os.path.join(builds, 'techo5-cheesecake-boot_b.img')
    hwfixup = a.hwfixup or os.path.join(repo_root(), 'build', 'cheesecake-hwfixup', 'cheesecake_hwfixup.ko')
    cmd = [sys.executable, os.path.join(HERE, 'linux', 'build-cheesecake-image.py'), '--unit', root,
           '--inputs', a.inputs, '--boot', files['boot_a'], '--uboot', files['uboot_b'], '-o', image]
    if os.path.exists(hwfixup):
        cmd += ['--hwfixup', hwfixup]
        if a.hwfixup_args:
            cmd += ['--hwfixup-args', a.hwfixup_args]
    run_tool(cmd, 'the slot-B image')
    with open(image, 'rb') as f:
        if not is_techo5_fit(f.read()):
            fail('%s is not a TECHO5 slot-B image' % image)
    with open(files['boot_b'], 'rb') as f:
        boot_b = fit_image(f.read())
    if boot_b and is_techo5_fit(boot_b):
        note('boot_b already holds a TECHO5 image (an earlier run of this installer)')
    else:
        note("boot_b holds firebreak's TWRP: the way back to it is firebreak's own backup, "
             "%s" % os.path.join(fb_backup, 'boot_b.bin'))

    # ---------------------------------------------------------------------------------------- 5
    step('Wi-Fi and Home Assistant identity')
    wifi_conf, name, psk, shown, key_file = identity(a, adb, root)
    models = None
    have_models = int(adb.sh('ls %s/models/*.tflite 2>/dev/null | wc -l' % STATE) or 0)
    if have_models == 0:
        models = fetch_models(a.work, a.wake_words)
    else:
        note('%d wake word models already on the unit' % have_models)

    if a.dry_run:
        print('\nDry run: checks, backups and the build are done; nothing written to %s.' % a.serial)
        print('  backup:       %s' % m0)
        print('  slot-B image: %s' % image)
        print('  rootfs:       none (--rescue-only: no cheesecake board exists in echod yet)')
        return

    # ---------------------------------------------------------------------------------------- 6
    step('boot_b, slot B')
    write_boot_b(unit, image)

    step('userdata: identity')
    adb.sh('umask 022; mkdir -p %s %s %s; chmod 700 /data/techo5-store %s %s %s'
           % (STORE, LINUX_DIR, STATE, STORE, LINUX_DIR, STATE))
    if a.rootfs:
        unpack_rootfs(unit, a.rootfs, stage)
    tmp = os.path.join(a.work, 'provision-' + a.serial)
    os.makedirs(tmp, mode=0o700, exist_ok=True)
    os.chmod(tmp, 0o700)

    def push_text(text, remote, mode='600'):
        push_text_file(adb, tmp, text, remote, mode)

    if ssh_key:
        adb.sh('mkdir -p %s/ssh; chmod 700 %s/ssh' % (STATE, STATE))
        have = adb.sh('cat %s/ssh/authorized_keys 2>/dev/null' % STATE)
        if ssh_key.split()[1] not in have:
            push_text('\n'.join(x for x in (have, ssh_key) if x) + '\n', STATE + '/ssh/authorized_keys')
        note('SSH key set')
    if wifi_conf:
        push_text(wifi_conf, LINUX_DIR + '/wifi.conf')
        note('Wi-Fi network written')
    if name:
        push_text(name, STATE + '/name')
        push_text(psk, STATE + '/psk')
        note("provisioned '%s'" % name)
    if models:
        adb.sh('mkdir -p %s/models' % STATE)
        for m in sorted(os.listdir(models)):
            adb.push(os.path.join(models, m), STATE + '/models/' + m)
        adb.sh('chmod 644 %s/models/*' % STATE)
    os.rmdir(tmp)
    adb.sh('rm -rf %s; sync' % stage)

    # ---------------------------------------------------------------------------------------- 7
    step('first boot of slot B')
    print("   Unplug the Dot's power, hold Volume-Up, plug it back in and keep holding about 10 s. "
          'Afterwards a power-on without Volume-Up starts Fire OS from slot A.')
    wait_healthy(a, shown, key_file, a.rootfs is not None)


if __name__ == '__main__':
    run_main(main)
