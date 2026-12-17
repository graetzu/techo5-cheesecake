# techo5-cheesecake

Echo Dot with Clock (5th Generation, 2022, model `AEOCZ`, codename **cheesecake**) support for
[TECHO5](https://github.com/HuskerMinion/techo5-dot): a local Home Assistant voice satellite, no Fire
OS, no Alexa, no cloud. Adapted from techo5-dot's existing Echo Dot 5th gen (cannoli) support -
cheesecake is cannoli's clock variant, the same MT8519 SoC, the same Wi-Fi/Bluetooth chip and (on the
one unit this has run on) the same microphone converter and amplifier at the same I2C addresses.

> [!IMPORTANT]
> **Run on one Cheesecake so far, 2026-12-17.** Root, a first Linux boot with Wi-Fi and SSH, the
> speaker and the microphones, and a boot-default flip (TECHO5 by default, Fire OS on Volume-Up) all
> confirmed working on that one unit. Nothing here is from Amazon or HuskerMinion; it is a set of
> changes on top of their published, open-source tools, written and tested the same day the rooting
> route (firebreak's `unlock --device cheesecake`) itself first worked on real hardware. Treat a first
> run of this on your own unit as a test, keep firebreak's backup, and please open an issue with what
> worked and what did not.

## Status

| Piece | Status |
| --- | --- |
| Root (firebreak `unlock --device cheesecake`) | Works - [Gamer92000/firebreak](https://github.com/Gamer92000/firebreak)'s own route, not this repo's |
| First Linux boot (kernel, Wi-Fi, SSH) | Works, `--rescue-only` (see below) |
| Speaker | Works (MAX98396 on this unit; TAS2764 boards untried) |
| Microphones | Works (AK5704 on this unit; TLV320ADC5140 boards untried) |
| Boot-default flip (TECHO5 without a button) | Works; **no RAM-only probe exists yet** - see `tools/cheesecake-boot-default.py`'s docstring |
| Clock display / LED ring | Not attempted. `ring=none` by default in the hwfixup module |
| Home Assistant integration (`echod`) | **Does not exist.** No `cheesecake` board in techo5's `echod` yet: this gets you a Linux rescue environment with audio, not a working voice satellite |
| Root filesystem | **Does not exist.** `install-cheesecake.py` only supports `--rescue-only` until the `echod` board above exists |

So: this gets a Cheesecake to a Linux rescue shell, over Wi-Fi and SSH, with a working speaker and
microphones you can use by hand over ALSA - and, separately, makes TECHO5 the thing it boots by
default. It does **not** yet get you a working Home Assistant voice satellite: that needs a `cheesecake`
board in [HuskerMinion/techo5](https://github.com/HuskerMinion/techo5)'s `echod`, which is the next
piece, not in this repository yet.

## Install

Clone this repository, [HuskerMinion/techo5-dot](https://github.com/HuskerMinion/techo5-dot) and
[Gamer92000/firebreak](https://github.com/Gamer92000/firebreak) next to each other:

```sh
git clone https://github.com/HuskerMinion/techo5-dot
git clone https://github.com/Gamer92000/firebreak
git clone <this repository>
```

Copy this repository's `tools/` into `techo5-dot/tools/` (overlaying, not replacing anything -
cheesecake's files are all new names):

```sh
cp -r techo5-cheesecake/tools/* techo5-dot/tools/
cd techo5-dot
python3 tools/fetch-inputs.py --device dot --dot . --out inputs
```

### Hardware

USB is the same 3x3 matrix of gold test pads under the base's rubber foot that cannoli's is (confirmed
on this one unit): GND the centre pad, D- straight below it, D+ the corner pad to its left, board
printed side up. Leave +5V unconnected; the Echo runs from its own power adapter.
[firebreak's cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md#connect-usb)
has the picture.

### 1. Root it

```sh
cd firebreak
uv run firebreak unlock --device cheesecake
```

firebreak's own backup (`<data>/firebreak-backups/cheesecake-<serial>`, `~/.local/share` on Linux and
macOS) is kept after this and is the way back to stock if anything below goes wrong before step 3.

### 2. A patched `wpa_supplicant` and a Linux host

Alpine's own `wpa_supplicant` does not join a Wi-Fi network on this Wi-Fi driver (the same MediaTek
RSNE issue as the Echo Dot 3rd gen and cannoli). Build the patched one **on a Linux machine** (the
cross-compiler toolchain it downloads is a Linux x86_64 binary; it will not run on macOS or Windows
directly):

```sh
bash tools/linux/build-wpa-supplicant.sh
```

Copy `build/wpa_supplicant/wpa_supplicant` back to the computer running the installer below (same
relative path, `techo5-dot/build/wpa_supplicant/wpa_supplicant`) if that is not the same machine.

### 3. Install

```sh
python3 tools/install-cheesecake.py --serial <serial> --dry-run
python3 tools/install-cheesecake.py --serial <serial> --name Kitchen
```

This is `--rescue-only` only for now (see Status above): no root filesystem exists yet, so it leaves
the unit running TECHO5's rescue environment - a shell over Wi-Fi/SSH and the unit's own USB console,
with the speaker and microphones usable by hand over ALSA, once the kernel module below is in place.

### 4. Speaker and microphones (optional)

Needs Amazon's own GPL kernel source for this unit's build (`Echo_Dot_5th_Gen_Clock_src-<version>.tar.bz2`
from Amazon's [open source notices page](https://www.amazon.com/gp/help/customer/display.html/?nodeId=201626480)
for "Echo Dot (5th Generation) with Clock" - get the exact build your unit reports, and an older one
too for `FILL` if that build's drop lacks `scripts/config` and some of `scripts/dtc/*` the way the
builds tried here did), and a Linux machine (same cross-compiler as step 2, plus a system `dtc` and,
for the one missing file neither Amazon drop had, any reasonably recent Linux kernel tree's
`scripts/config` - see `tools/linux/build-cheesecake-hwfixup.sh`'s own docstring for exactly what each
environment variable needs and why):

```sh
FILL=<older drop>/kernel/mediatek/5.4 GENERIC_FILL=<a Linux kernel tree, for scripts/config> \
  bash tools/linux/build-cheesecake-hwfixup.sh <newer drop>/platform.tar <stock boot.img> <unit's own>/m0/modules/*.ko
```

`<stock boot.img>` and the modules are the unit's own, from firebreak's backup
(`backups/<serial>/m0/` after `install-cheesecake.py` has pulled them, or firebreak's own backup's
`boot_a.bin`, cut to its FIT with `fit_image()` in `tools/linux/build-cheesecake-image.py`). Copy the
resulting `build/cheesecake-hwfixup/cheesecake_hwfixup.ko` to the installer's machine at that same path
and re-run `install-cheesecake.py` (it picks it up automatically, `--hwfixup` to point elsewhere), or
push it straight to a unit already installed and `insmod` it over SSH.

The hwfixup module brings up whichever amplifier and microphone converter the unit answers with
(`dmesg | grep hwfixup` says which); the clock display is untouched (`ring=none`). Once it is loaded,
the AFE's own crossbar switches still need setting before ALSA will actually pass audio - the exact
`amixer` controls this needed on the one unit tried are in `tools/linux/cheesecake-hwfixup/cheesecake_hwfixup.c`'s
header comment and in [HuskerMinion/techo5](https://github.com/HuskerMinion/techo5)'s
`echod/internal/hardware/speaker/paths_cannoli.go` and `echod/internal/hardware/mic/device_cannoli.go`
and `ak5704_cannoli.go` (cheesecake's routing matched cannoli's exactly on this unit).

### 5. Boot TECHO5 by default (optional)

Without this, every reboot or power loss lands back in Fire OS, and getting back to TECHO5 needs
Volume-Up held through the next power-on. With it, that is reversed:

```sh
python3 tools/cheesecake-boot-default.py --serial <serial> techo5
```

**Read `tools/cheesecake-boot-default.py`'s own docstring before running this on your unit.** It
rewrites slot A's U-Boot, which starts every boot; the only way back if it ever fails to start is
firebreak's BL2 route over the soldered USB pads again. It needs `llvm-mc`, `ld.lld` and
`llvm-objcopy` (LLVM) installed. `cheesecake-boot-default.py fireos` reverses it.

## What's next

A `cheesecake` board in techo5's `echod` (the Go daemon that actually speaks to Home Assistant): most
of cannoli's board file should carry over close to unchanged, going by how much of this repository's
own tooling did. That, and characterizing the clock display enough to leave it showing the time while
TECHO5 runs, are the two pieces this repository does not have yet.

## License

MIT (see `LICENSE`), except `tools/linux/cheesecake-hwfixup/`, which is GPL-2.0 (see `NOTICE.md`).
