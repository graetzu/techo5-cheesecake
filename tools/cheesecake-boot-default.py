#!/usr/bin/env python3
"""Choose what an Echo Dot with Clock (5th gen, cheesecake) boots when no button is held: TECHO5 or
Fire OS.

    python3 tools/cheesecake-boot-default.py --serial <serial> techo5   # TECHO5 by default
    python3 tools/cheesecake-boot-default.py --serial <serial> fireos   # back to Fire OS by default

Adapted from cannoli-boot-default.py. cheesecake's rooted uboot_a carries the same button hook as
cannoli's (firebreak's uboot_buttons.S, its marker renamed for cheesecake -
firebreak/firebreak/assets/cheesecake/uboot_buttons.S and root-a.json), planted at a different payload
offset than cannoli's U-Boot but otherwise the same code, assembled and linked the same way (llvm-mc,
ld.lld, llvm-objcopy - firebreak's own test, test_the_button_hook_assembles_from_its_source, builds it
the same way and checks it against root-a.json). The hook reads Volume-Up twice over I2C bus 4, register
0xf0, 20 ms apart; as firebreak installs it, it sets `mtk_boot` (boot_b, TECHO5) only when both reads
show it held, and leaves the stock path (Fire OS) otherwise. `techo5` below writes the same hook with
that inverted: boot_b unless Volume-Up is held on both reads. A failed I2C read or U-Boot's own boot
request still go the stock way (Fire OS), the same as cannoli's.

No RAM-only probe exists here yet. firebreak's BL2 RAM-load-and-run, which cannoli-boot-default.py uses
for its `probe` action, did not make the uploaded hook answer fastboot's getvar on the one Cheesecake it
was tried on (2026-12-17): `fastboot getvar product` kept answering the stock bootloader's plain
"cheesecake", polled for 30 s after the upload, not the hook's marker. Nothing was written in that
attempt (confirmed: uboot_a's sha256 was the same before and after it). Why the RAM probe does not show
the hook running is not known. This tool's `techo5` and `fireos` write uboot_a directly instead, which on
that unit was verified three independent ways before the first write ever used it: the freshly assembled
original hook matched firebreak's own pinned root-a.json byte for byte, matched that unit's actual
running uboot_a byte for byte, and the full patched image this tool makes differed from the original in
nothing but the hook's region and its FIT hash. Run on that one Cheesecake, 2026-12-17: `techo5` written
and read back, and the unit then booted TECHO5 with no button held and Fire OS with Volume-Up held, both
confirmed. If you try this on another unit, please open an issue with what worked and what did not.

The image is made here from the unit's own rooted uboot_a, read live over adb: cheesecake's root-a is
not one fixed image the way cannoli's is (firebreak roots whichever of six builds a unit already runs),
so this tool checks the live uboot_a is either its own fireos or techo5 image before writing, rather than
pinning one fixed hash.

  techo5  from rooted Fire OS over adb: checks uboot_a is this tool's own fireos or techo5 image, pushes
  fireos  the other, checks it on the unit, writes it (ubiupdatevol) and reads it back. A readback that
          differs puts the previous image back before anything reboots. The write runs on the unit in a
          session of its own, so a USB cable that drops does not cut it short, and Ctrl-C is ignored
          until it is written and read back.

Once TECHO5 is the default, Fire OS is Volume-Up at power-on; a reboot from Fire OS lands in TECHO5.
Linux and macOS (needs llvm-mc, ld.lld and llvm-objcopy: LLVM); Windows is untried. No --ssh yet (from
TECHO5, as cannoli-boot-default.py's has): run this from Fire OS over adb.
"""
import argparse
import hashlib
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from techo5lib import Adb, confirm, default_dir, fail, hash_file, note, repo_root, run_main, step  # noqa: E402

IMAGE_SIZE = 1032192
PAYLOAD_AT = 0xCC
PAYLOAD_LEN = 990008
LOADED = 0x44E00000
# firebreak's root-a.json, change index 3: the "fdt" long help the button hook replaces, and the whole
# region it (and its zero padding) take up. firebreak's own NOTICE header comes first, 0x50 bytes, then
# the hook; both unchanged from firebreak's own image here.
BUTTONS = 0xD5840
HOOK_AT = BUTTONS + 0x50
REGION_LEN = 1834
# The stock functions the button hook calls, where this unit's U-Boot has them (firebreak's
# root-a.json/cheesecake.py; the same on every unit so far).
STOCK_FUNCS = {
    "stock_dm_i2c_read": 0x44E4652C,
    "stock_env_set": 0x44E247FC,
    "stock_fastboot_okay": 0x44E3F0E8,
    "stock_get_active": 0x44E01558,
    "stock_i2c_get_chip_for_bus": 0x44E469B4,
    "stock_recovery_cache": 0x44F115B0,
    "stock_udelay": 0x44E932C8,
}

# firebreak's own uboot_buttons.S for cheesecake: boot_b (TECHO5) only when Volume-Up reads held on
# both I2C reads, the stock path (Fire OS) otherwise. Copied here, not read from the unit, so `fireos`
# needs no backup to go back to.
FIREOS_DEFAULT_SOURCE = """\
.section .text
.balign 4
.global button_hook, product_hook, marker, marker_first, marker_second, marker_state
button_hook:
    stp x29, x30, [sp, #-64]!
    stp x19, x20, [sp, #16]
    stp x21, x22, [sp, #32]
    mov x19, x29
    mov x29, sp
    bl stock_get_active
    mov w20, w0
    adr x21, marker_state
    mov w0, #'E'
    strb w0, [x21]
.if !PROBE
    ldr w0, [x19, #116]
    cbnz w0, priority
.endif
    mov w0, #4
    mov w1, #8
    mov w2, #1
    add x3, sp, #48
    str xzr, [x3]
    bl stock_i2c_get_chip_for_bus
    cbnz w0, done
    ldr x0, [sp, #48]
    cbz x0, done
    mov w1, #0xf0
    add x2, sp, #56
    mov w3, #1
    bl stock_dm_i2c_read
    cbnz w0, done
    ldrb w22, [sp, #56]
    mov w0, w22
    adr x1, marker_first
    bl byte_hex
    mov x0, #20000
    bl stock_udelay
    ldr x0, [sp, #48]
    mov w1, #0xf0
    add x2, sp, #56
    mov w3, #1
    bl stock_dm_i2c_read
    cbnz w0, done
    ldrb w0, [sp, #56]
    adr x1, marker_second
    bl byte_hex
    mov w0, #'N'
    strb w0, [x21]
    and w0, w22, #0x0c
    cmp w0, #0x08
    b.ne done
    ldrb w0, [sp, #56]
    and w0, w0, #0x0c
    cmp w0, #0x08
    b.ne done
    mov w0, #'U'
    strb w0, [x21]
.if !PROBE
    adr x0, boot_variable
    adr x1, recovery_command
    bl stock_env_set
    cbnz w0, env_failure
    mov w20, #1
    mov w0, #1
    str w0, [x19, #120]
    adr x1, stock_recovery_cache
    strb w0, [x1]
.endif
done:
    mov w0, w20
    ldp x19, x20, [sp, #16]
    ldp x21, x22, [sp, #32]
    ldp x29, x30, [sp], #64
    ret
.if !PROBE
priority:
    mov w0, #'P'
    strb w0, [x21]
    b done
env_failure:
    mov w0, #'E'
    strb w0, [x21]
    b done
.endif
byte_hex:
    adr x3, hex_digits
    ubfx w2, w0, #4, #4
    ldrb w2, [x3, x2]
    strb w2, [x1]
    and w2, w0, #15
    ldrb w2, [x3, x2]
    strb w2, [x1, #1]
    ret
product_hook:
    adr x0, marker
    b stock_fastboot_okay
hex_digits: .ascii "0123456789abcdef"
marker: .ascii "cheesecake-keys-"
marker_first: .ascii "??-"
marker_second: .ascii "??-"
marker_state: .asciz "?"
boot_variable: .asciz "mtk_boot"
recovery_command:
    .asciz "mw.l ${loadaddr} 0 1;ubi read ${loadaddr} boot_b;bootm ${loadaddr};reset"
"""

# The same hook with the two button-held comparisons' branch targets swapped: "held on both reads" (the
# pressed pattern, (byte & 0x0c) == 0x08, on both the first and the second I2C read) reaches `done`
# without setting mtk_boot (Fire OS stands), and anything else (not held, or a short hold that missed
# one of the two reads) reaches `set_boot_b`, which is firebreak's own code unchanged: it sets
# `mtk_boot` to read slot B's recovery out of UBI and boot it (TECHO5).
TECHO5_DEFAULT_SOURCE = FIREOS_DEFAULT_SOURCE.replace(
    "    mov w0, #'N'\n"
    "    strb w0, [x21]\n"
    "    and w0, w22, #0x0c\n"
    "    cmp w0, #0x08\n"
    "    b.ne done\n"
    "    ldrb w0, [sp, #56]\n"
    "    and w0, w0, #0x0c\n"
    "    cmp w0, #0x08\n"
    "    b.ne done\n"
    "    mov w0, #'U'\n"
    "    strb w0, [x21]\n"
    ".if !PROBE\n",
    "    mov w0, #'U'\n"
    "    strb w0, [x21]\n"
    "    and w0, w22, #0x0c\n"
    "    cmp w0, #0x08\n"
    "    b.ne set_boot_b\n"
    "    ldrb w0, [sp, #56]\n"
    "    and w0, w0, #0x0c\n"
    "    cmp w0, #0x08\n"
    "    b.ne set_boot_b\n"
    "    mov w0, #'N'\n"
    "    strb w0, [x21]\n"
    "    b done\n"
    "set_boot_b:\n"
    ".if !PROBE\n",
)
assert TECHO5_DEFAULT_SOURCE != FIREOS_DEFAULT_SOURCE

STAGE = "/data/local/tmp/techo5-uboot_a.img"
END = "T5-END"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def _need_tool(exe):
    import shutil

    if not shutil.which(exe):
        fail("%s is not installed (llvm-mc, ld.lld and llvm-objcopy, from LLVM, are needed to assemble "
             "the button hook)" % exe)


def assemble(source):
    """source (PROBE=0) assembled and linked at HOOK_AT in LOADED, against STOCK_FUNCS, with llvm-mc,
    ld.lld and llvm-objcopy: the same tools and the same way firebreak's own test
    (test_the_button_hook_assembles_from_its_source) builds this hook."""
    for exe in ("llvm-mc", "ld.lld", "llvm-objcopy"):
        _need_tool(exe)
    with tempfile.TemporaryDirectory() as tmp:
        s_path = os.path.join(tmp, "hook.s")
        with open(s_path, "w") as f:
            f.write(".set PROBE, 0\n")
            for name in STOCK_FUNCS:
                f.write(".hidden %s\n" % name)
            f.write(source)
        o_path, elf_path, bin_path = (os.path.join(tmp, n) for n in ("hook.o", "hook.elf", "hook.bin"))
        subprocess.run(["llvm-mc", "-triple=aarch64", "-filetype=obj", "-o", o_path, s_path], check=True)
        subprocess.run(
            ["ld.lld", "-o", elf_path, "-Ttext=%#x" % (LOADED + HOOK_AT)]
            + ["--defsym=%s=%#x" % (name, addr) for name, addr in STOCK_FUNCS.items()] + [o_path],
            check=True, stderr=subprocess.DEVNULL)
        subprocess.run(["llvm-objcopy", "-O", "binary", "--only-section=.text", elf_path, bin_path], check=True)
        with open(bin_path, "rb") as f:
            return f.read()


def fit_image(data):
    if data[:4] != b"\xd0\x0d\xfe\xed":
        return None
    total = int.from_bytes(data[4:8], "big")
    return data[: total + (-total % 4096)]


def fdt_module():
    spec = importlib.util.spec_from_file_location(
        "build_cheesecake_image",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "linux", "build-cheesecake-image.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def make(root_a, hook_bytes):
    """root_a (this unit's own rooted uboot_a) with the button hook's region replaced by hook_bytes,
    zero-padded to REGION_LEN - 0x50, and the payload's FIT hash fixed up to match. The hash's own
    position is found by content (fdt's /images/kernel-1/hash-1), not assumed at a fixed offset: it
    moves with this unit's own payload length, which can differ by build."""
    if len(root_a) != IMAGE_SIZE:
        fail("uboot_a is %d bytes, not %d" % (len(root_a), IMAGE_SIZE))
    if len(hook_bytes) > REGION_LEN - 0x50:
        fail("the assembled hook is %d bytes, more than the %d this tool knows is free"
             % (len(hook_bytes), REGION_LEN - 0x50))
    data = bytearray(root_a)
    fit = fit_image(bytes(data))
    if fit is None:
        fail("uboot_a has no FIT header")
    fdt = fdt_module().Fdt(fit)
    hash1 = fdt.get("/images/kernel-1/hash-1", "value")
    hash_at = bytes(data).find(hash1)
    if hash_at < 0:
        fail("could not find uboot_a's FIT hash-1 value in the image, to update it")
    new_region = hook_bytes + b"\x00" * (REGION_LEN - 0x50 - len(hook_bytes))
    at = PAYLOAD_AT + HOOK_AT
    data[at : at + len(new_region)] = new_region
    payload = bytes(data[PAYLOAD_AT : PAYLOAD_AT + PAYLOAD_LEN])
    data[hash_at : hash_at + 32] = hashlib.sha256(payload).digest()
    return bytes(data)


def images_from(root_a):
    """{'fireos': ..., 'techo5': ...}, built from this unit's own root_a. Each is checked to differ from
    root_a in nothing but the hook's region and the FIT hash before it is trusted."""
    out = {}
    for name, source in (("fireos", FIREOS_DEFAULT_SOURCE), ("techo5", TECHO5_DEFAULT_SOURCE)):
        image = make(root_a, assemble(source))
        changed = sum(1 for a, b in zip(root_a, image) if a != b)
        if changed > REGION_LEN + 32:
            fail("building the %s image touched %d bytes, more than the hook's region and its hash; "
                 "nothing was written" % (name, changed))
        out[name] = image
    return out


def uninterrupted(unit):
    """SIGINT ignored for the span of a write that must not be cut short."""
    import contextlib
    import signal

    @contextlib.contextmanager
    def _ctx():
        sigint = signal.signal(signal.SIGINT, signal.SIG_IGN)
        stdin, spawn = unit.stdin, unit.spawn
        unit.stdin = subprocess.DEVNULL
        if os.name == "nt":
            unit.spawn = dict(spawn, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        try:
            yield
        finally:
            unit.stdin, unit.spawn = stdin, spawn
            signal.signal(signal.SIGINT, sigint)

    return _ctx()


def checked(adb, command, what):
    out = adb.sh("%s; echo %s" % (command, END))
    if not out.endswith(END):
        fail("no complete answer from the unit for %s (%r)" % (what, out[-200:]))
    return out[: -len(END)].strip()


def uboot_a_node(unit):
    vols = checked(unit, 'for d in /sys/class/ubi/ubi0_*; do [ "$(cat $d/name 2>/dev/null)" = uboot_a ] && '
                         'echo "${d##*/} $(cat $d/data_bytes)"; done', "the uboot_a volume").split()
    if len(vols) != 2 or int(vols[1]) != IMAGE_SIZE:
        fail("no uboot_a volume of %d bytes on the unit (%r)" % (IMAGE_SIZE, vols))
    return "/dev/" + vols[0]


def read_node(serial, adb_exe, node):
    r = subprocess.run([adb_exe, "-s", serial, "exec-out", "cat", node], stdout=subprocess.PIPE)
    if r.returncode != 0 or len(r.stdout) != IMAGE_SIZE:
        fail("reading %s from the unit failed or returned %d bytes, not %d" % (node, len(r.stdout), IMAGE_SIZE))
    return r.stdout


def detached(unit, command, done, seconds=180, every=1):
    """Runs command on the unit in a session of its own (setsid, HUP ignored) and waits for the exit
    code it leaves in done, going on past a dropped USB connection rather than cutting the write short."""
    if "'" in command:
        raise ValueError("a detached command is quoted with single quotes: %r" % command)
    unit.sh("rm -f {d} {d}.tmp {d}.log; (trap '' HUP INT TERM PIPE; S=$(command -v setsid); $S sh -c '"
            "({c}) </dev/null >{d}.log 2>&1; echo rc=$? >{d}.tmp; mv {d}.tmp {d}' </dev/null >/dev/null 2>&1 &)"
            .format(d=done, c=command))
    start, away = time.time(), False
    while time.time() - start < seconds:
        out = unit.sh("cat %s 2>/dev/null; echo %s" % (done, END))
        if out.endswith(END):
            m = re.match(r"rc=(\d+)", out)
            if m:
                return int(m[1])
            if away:
                note("the unit answers again; the write is still going")
                away = False
        elif not away:
            note("no answer from the unit: waiting for it (the write goes on without this connection)")
            away = True
        time.sleep(every)
    return None


def put(unit, serial, adb_exe, node, image, what, busybox, previous=None):
    """Writes image to uboot_a and reads it back; write() calls it inside uninterrupted(). previous, when
    given, is what was there before: a readback that differs puts it back (checked the same way) before
    failing, rather than leaving the unit on neither image. busybox is the on-unit path to a pushed
    static busybox: Fire OS's own shell has no sha256sum."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "uboot_a.img")
        with open(path, "wb") as f:
            f.write(image)
        unit.push(path, STAGE)
    staged = checked(unit, "%s sha256sum %s" % (busybox, STAGE), "the staged image").split()[:1]
    if staged != [sha256(image)]:
        unit.sh("rm -f " + STAGE)
        fail("the image pushed to the unit differs from %s; uboot_a was not touched" % what)
    done = STAGE + ".rc"
    rc = detached(unit, "$(command -v ubiupdatevol || echo /vendor/bin/ubiupdatevol) %s %s" % (node, STAGE), done)
    if rc is None:
        fail("no word from the unit for 3 minutes while it wrote %s. Do not power it off or reboot it: once "
             "it answers again, run this again." % what)
    log = checked(unit, "cat %s.log 2>/dev/null; rm -f %s %s %s.log" % (done, STAGE, done, done), "the write's output")
    back = sha256(read_node(serial, adb_exe, node))
    if rc == 0 and back == sha256(image):
        return
    if previous is None:
        fail("uboot_a differs from %s after writing it (sha256 %s). Do not reboot: write the previous "
             "uboot_a back by hand now (ubiupdatevol %s <it>)." % (what, back, node))
    note("the readback differs (rc=%d, sha256 %s, %s): putting the previous uboot_a back"
         % (rc, back, log or "no output"))
    put(unit, serial, adb_exe, node, previous, "the previous uboot_a", busybox)
    fail("writing uboot_a did not read back; the previous one is back in place and checked")


def reboot_and_wait(a, unit, target):
    """Only fireos is waited for here (adb): recognizing TECHO5 coming up needs watching its USB
    console (CONSOLE_TECHO5 in techo5lib's list_consoles), which install-cannoli.py's wait_healthy does
    and this tool does not duplicate yet."""
    unit.reboot()
    if target == "techo5":
        note("rebooting; check the unit's USB console (\"Echo Dot 5 Linux\") for TECHO5 coming up")
        return
    wait_for_adb(a, unit)
    print("   Fire OS booted by default")


def wait_for_adb(a, unit):
    end = time.time() + 240
    while time.time() < end:
        if unit.state() == "device":
            return
        time.sleep(3)
    fail("timed out waiting for Fire OS on adb")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=("techo5", "fireos"))
    p.add_argument("--serial", required=True)
    p.add_argument("--adb", default="adb")
    p.add_argument("--reboot", action="store_true", help="reboot afterwards and wait for the default to come up")
    p.add_argument("--force", action="store_true", help="do not ask before writing")
    p.add_argument("--backups", default=default_dir("TECHO5_BACKUPS", "backups"),
                   help="unused for now; kept for symmetry with the other tools")
    p.add_argument("--inputs", default=os.environ.get("TECHO5_INPUTS") or os.path.join(repo_root(), "inputs"),
                   help="tools/fetch-inputs.py's output, for busybox.static")
    a = p.parse_args()

    unit = Adb(a.serial, a.adb)
    step("device %s" % a.serial)
    if unit.state() not in ("device", "recovery"):
        fail("adb does not see %s: boot Fire OS (no button, or Volume-Up held if TECHO5 is already the "
             "default), or TWRP" % a.serial)
    if unit.sh("id -u") != "0":
        unit.root()
        if unit.sh("id -u") != "0":
            fail("adb on the unit is not root: this needs firebreak's rooted slot A")
    if unit.sh("getprop ro.boot.slot_suffix") not in ("_a", ""):
        fail("Fire OS is not running from slot A")
    node = uboot_a_node(unit)
    root_a = read_node(a.serial, a.adb, node)

    step("building the fireos and techo5 images from this unit's own uboot_a")
    imgs = images_from(root_a)
    now = sha256(root_a)
    known = {sha256(data): name for name, data in imgs.items()}
    if now not in known:
        fail("uboot_a on the unit (sha256 %s) is neither this tool's fireos nor its techo5 image: not "
             "touching it." % now)
    said = {"techo5": "TECHO5 by default", "fireos": "Fire OS by default"}
    note("uboot_a currently boots %s" % said[known[now]])
    if known[now] == a.action:
        print("   already boots %s; nothing to do" % said[a.action])
        return
    previous, image = imgs[known[now]], imgs[a.action]

    step("writing uboot_a (%s, %s)" % (node, said[a.action]))
    lines = ["This rewrites slot A's U-Boot, which starts every boot of the unit.",
             "If it ever fails to start, only firebreak's BL2 route over the soldered USB pads gets it back.",
             "Run on one Cheesecake so far (2026-12-17): written, read back, and booted both ways."]
    if a.action == "techo5":
        lines.append("Afterwards a power-on without a button boots TECHO5; Fire OS is Volume-Up held at power-on.")
    confirm(a.force, lines, word="WRITE")
    busybox_local = os.path.join(a.inputs, "busybox.static")
    if not os.path.exists(busybox_local):
        fail("no %s (tools/fetch-inputs.py in techo5): Fire OS's own shell has no sha256sum" % busybox_local)
    busybox = "/data/local/tmp/busybox"
    unit.push(busybox_local, busybox)
    unit.sh("chmod 755 " + busybox)
    if checked(unit, "%s sha256sum %s" % (busybox, busybox), "the pushed busybox").split()[0] != hash_file(busybox_local):
        fail("the busybox pushed to the unit does not match %s" % busybox_local)
    note("Ctrl-C is ignored until uboot_a is written and read back")
    try:
        with uninterrupted(unit):
            put(unit, a.serial, a.adb, node, image, "the new uboot_a", busybox, previous=previous)
    finally:
        unit.sh("rm -f " + busybox)
    print("   uboot_a written and read back (sha256 %s)" % sha256(image))
    if a.reboot:
        reboot_and_wait(a, unit, a.action)
    else:
        note("the change takes effect at the next boot")


if __name__ == "__main__":
    run_main(main)
