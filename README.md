# techo5-cheesecake

Echo Dot with Clock (5th Generation, 2022, model `AEOCZ`, codename **cheesecake**) support for
[TECHO5](https://github.com/HuskerMinion/techo5-dot): a complete local Home Assistant voice satellite
with working speaker (including Amazon's factory EQ/limiter tuning), 3-microphone array, hardware
buttons, bottom RGB LED ring, and 5×21 dot-matrix clock display — no Fire OS, no Alexa, no cloud.

Adapted from `techo5-dot` and `techo5`'s existing Echo Dot 5th gen (`cannoli`) support: `cheesecake`
is `cannoli`'s clock variant, sharing the MT8519 SoC, MT7663 Wi-Fi/Bluetooth chip, audio front end
(eTDM1/eTDM2 at 96 kHz), and (on the unit tested) the same amplifier (`MAX98396`) and microphone
converter (`AK5704`) at the same I²C addresses, plus three 36-channel LED matrix drivers on `i2c@10019100`.

> [!IMPORTANT]
> **Verified end-to-end on one Cheesecake so far, 2026-12-17.** Root, slot-B Linux boot with Wi-Fi
> and SSH, full persistent rootfs on `/data`, `echod` Home Assistant voice satellite (`zero-psk`
> pairing, wake words, STT/TTS, echo cancellation, Sendspin), factory speaker EQ adoption from
> `system_a`, hardware buttons, bottom RGB LED ring (`LP5036`), 5×21 dot-matrix clock display
> (`AW21036` × 3, live clock + auto-brightness + timer/alarm indicators + Home Assistant text/scroll
> actions), and boot-default flip (TECHO5 by default, Fire OS on Volume-Up) are all confirmed working
> across cold reboots on that unit.
>
> Nothing here is from Amazon or HuskerMinion; it is a set of changes on top of their published,
> open-source tools. Treat a first run on your own unit as a test, keep firebreak's backup, and
> please open an issue with your board's chip variants and what worked or did not.

## Status

| Piece | Status |
| --- | --- |
| Root (firebreak `unlock --device cheesecake`) | Works — [Gamer92000/firebreak](https://github.com/Gamer92000/firebreak)'s own route |
| Slot-B Linux boot (kernel, Wi-Fi, SSH, USB console) | Works (`install-cheesecake.py --rescue-only`) |
| Persistent root filesystem (`/data/techo5-store`) | Works (`rootfs-cheesecake`, `build-dot-rootfs.py --board cheesecake`, `push-cheesecake-rootfs.py`) |
| Home Assistant voice satellite (`echod`) | Works (`-tags dot,cannoli,cheesecake`, `zero-psk` pairing, 11 open-source wake words, AEC, Sendspin) |
| Speaker + factory EQ (`GSE_Singleton_DEQ.cfg`) | Works (`MAX98396` + read-only `system_a` adoption via `ubiblock`; `TAS2764` boards untried) |
| Microphones | Works (3-mic `AK5704` at 96 kHz + hardware echo reference; `TLV320ADC5140` boards untried) |
| Hardware buttons (Vol+/Vol−/Action/Mute) | Works (`gpio-keys` + `gpio-privacy`) |
| Bottom RGB LED ring | Works (`LP5036` at `0x31` confirmed; `IS31FL3246` / `AW21036` supported via `hwfixup.args`) |
| 5×21 LED clock display + Timer/Alarm dots | Works (`AW21036` at `0x34/0x37/0x35` confirmed; `LP5036` / `IS31FL3246` supported via `/sys/class/leds/*:frame_{0,1,2}`), live clock, ambient auto-brightness, HA entities & `display_text` / `display_clear` actions |
| Boot-default flip (TECHO5 without a button) | Works (TECHO5 default, hold Volume-Up for Fire OS); **no RAM-only probe yet** — read `tools/cheesecake-boot-default.py`'s docstring first |
| Bluetooth stack | Optional — not built in this repo yet (uses same MT7663/5.4 pattern as `cannoli`) |

## Repository layout

- `tools/` — overlays cleanly into `techo5-dot/tools/` (all new filenames, replaces nothing):
  - `install-cheesecake.py` — rescue boot_b installer
  - `cheesecake-boot-default.py` — flips default boot between Fire OS and TECHO5
  - `linux/build-cheesecake-image.py`, `linux/init-cheesecake`, `linux/build-cheesecake-hwfixup.sh`, `linux/cheesecake-kernel.sh`, `linux/cheesecake-hwfixup/` — slot-B ramdisk & audio/LED I²C fixup kernel module
  - `linux/rootfs-cheesecake/` — cheesecake rootfs overlay (loads `cheesecake_hwfixup.ko` + optional `/data/techo5-linux/hwfixup.args` directly from the rootfs, so `boot_b` does not need to be reflashed to update hardware nodes)
  - `linux/push-cheesecake-rootfs.py` — streams a `techo5-cheesecake` rootfs tarball over SSH into `/data/techo5-store/techo5/slots/`
- `echod/` — overlays cleanly into `techo5/echod/`:
  - `internal/layout/board_cheesecake.go` — cheesecake board definition (inherits `cannoli`)
  - `internal/update/arch_cheesecake.go` — `arm-cheesecake` update channel separation
  - `internal/component/all/all_cheesecake.go` — pulls in `clockmatrix` on `cheesecake` builds
  - `internal/feature/clockmatrix/clockmatrix.go` — native ESPHome 5×21 LED matrix clock, auto-brightness, timer/alarm indicator dots, scrolling text, and HA actions (`display_text`, `display_clear`)
- `patches/` — minimal patches for upstream files:
  - `techo5-echod-cheesecake.patch` — 4-line build-tag & catalog update for [HuskerMinion/techo5](https://github.com/HuskerMinion/techo5)
  - `techo5-dot-build-rootfs.patch` — adds `--board cheesecake` and `--hwfixup` to `techo5-dot/tools/linux/build-dot-rootfs.py`

## Install

Clone all four repositories side by side:

```sh
git clone https://github.com/HuskerMinion/techo5
git clone https://github.com/HuskerMinion/techo5-dot
git clone https://github.com/Gamer92000/firebreak
git clone https://github.com/graetzu/techo5-cheesecake
```

Overlay the cheesecake files and apply the two small patches:

```sh
cp -r techo5-cheesecake/tools/* techo5-dot/tools/
git -C techo5-dot apply ../techo5-cheesecake/patches/techo5-dot-build-rootfs.patch

cp -r techo5-cheesecake/echod/* techo5/echod/
git -C techo5 apply ../techo5-cheesecake/patches/techo5-echod-cheesecake.patch

cd techo5-dot
python3 tools/fetch-inputs.py --device dot --dot . --out inputs
```

### Hardware

USB is the same 3×3 matrix of gold test pads under the base's rubber foot as `cannoli` (confirmed on
this unit): GND the centre pad, D− straight below it, D+ the corner pad to its left, board printed
side up. **Never connect +5V**; the Echo runs from its own power adapter.
[firebreak's cannoli guide](https://github.com/Gamer92000/firebreak/blob/main/docs/cannoli.md#connect-usb)
has the picture.

### 1. Root it

```sh
cd firebreak
uv run firebreak unlock --device cheesecake
```

Keep firebreak's backup (`~/.local/share/firebreak-backups/cheesecake-<serial>` on Linux/macOS) — it
is your full recovery path back to stock Fire OS.

### 2. Build patched `wpa_supplicant` and `cheesecake_hwfixup.ko` (on Linux)

Alpine's stock `wpa_supplicant` does not associate on MediaTek's MT7663 driver, and
`cheesecake_hwfixup.ko` must be built against Amazon's matching 5.4 GPL kernel drop (`Echo_Dot_5th_Gen_Clock_src-<version>.tar.bz2`
from Amazon's [open source notices page](https://www.amazon.com/gp/help/customer/display.html/?nodeId=201626480)):

```sh
# On a Linux x86_64 host:
bash tools/linux/build-wpa-supplicant.sh

FILL=<older drop>/kernel/mediatek/5.4 GENERIC_FILL=<a Linux kernel tree, for scripts/config> \
  bash tools/linux/build-cheesecake-hwfixup.sh <newer drop>/platform.tar <stock boot.img> <unit's own>/m0/modules/*.ko
```

Copy `build/wpa_supplicant/wpa_supplicant` and `build/cheesecake-hwfixup/cheesecake_hwfixup.ko` into
the same relative paths under `techo5-dot/build/`.

### 3. Install the slot-B boot image

```sh
cd techo5-dot
python3 tools/install-cheesecake.py --serial <serial> --dry-run
python3 tools/install-cheesecake.py --serial <serial> --name Kitchen
```

This flashes `boot_b` with the TECHO5 rescue ramdisk (Fire OS stays untouched in slot A).

### 4. Build `echod`, helpers, and the persistent `cheesecake` rootfs

Cross-compile the Go binaries (works on macOS, Linux, or Windows with Go installed):

```sh
mkdir -p techo5-dot/bin

(cd techo5/echod && GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0 \
  go build -trimpath -ldflags="-s -w" -tags dot,cannoli,cheesecake \
  -o ../../techo5-dot/bin/echod-cheesecake ./cmd/echod)

(cd techo5-dot/cmd/ubiblock && GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0 \
  go build -trimpath -ldflags="-s -w" -o ../../bin/ubiblock .)

(cd techo5/cmd/btbridge && GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0 \
  go build -trimpath -ldflags="-s -w" -o ../../techo5-dot/bin/btbridge .)
```

Build the root filesystem tarball (embeds `cheesecake_hwfixup.ko` in `/usr/lib/techo5/` so
`boot.sh` can load audio/LEDs even if `boot_b` was flashed without it):

```sh
cd techo5-dot
python3 tools/linux/build-dot-rootfs.py \
  --board cheesecake \
  --daemon bin/echod-cheesecake \
  --release v0.1.1-cheesecake \
  --out build/techo5-cheesecake-rootfs.tar.gz
```

Stream and unpack the rootfs into `/data/techo5-store/techo5/slots/a` over SSH (no NAND flashing):

```sh
python3 tools/linux/push-cheesecake-rootfs.py --host <echo-ip> --only build/techo5-cheesecake-rootfs.tar.gz
```

Reboot into slot B. On first boot `boot.sh` automatically:
- loads `cheesecake_hwfixup.ko` (bringing up speaker, microphones, and any configured LED chips),
- adopts Amazon's factory speaker EQ (`GSE_Singleton_DEQ.cfg`, 59 files) and `VolumeCurves.xml` read-only from `system_a` via `ubiblock`,
- joins Wi-Fi with the unit's factory MAC address and syncs time via NTP,
- starts `echod` and advertises over mDNS (`_esphomelib._tcp`) for Home Assistant `zero-psk` discovery,
- commits the slot (`slot a: good`) once `echod` stays healthy for 90 seconds (and automatically falls back to rescue SSH if a slot ever fails 5 boots in a row).

### 5. Enable bottom LED ring & 5×21 clock display (no reflashing needed)

On `cheesecake`, both the bottom LED ring and the three 36-channel 5×21 clock matrix drivers sit on
`i2c@10019100` (`i2c-0`), and **boards can mix chip vendors** on the same bus!

On the unit tested here, a read-only I²C probe during early boot (while `led_power` and `disp_power`
regulators are still enabled before Linux's ~35 s late-init regulator cleanup) found:
- **Bottom LED ring:** TI `LP5036` at `0x31` (`/soc/i2c@10019100/lp5036@31`)
- **5×21 clock display:** 3× Awinic `AW21036` at `0x34` (`frame_0`), `0x37` (`frame_1`), `0x35` (`frame_2`)

Other cheesecake revisions in the device tree use:
- Ring: `lp5036@31`, `is31fl3246@31`, or `aw21036@36`
- Clock display (`frame_0 / frame_1 / frame_2`):
  - `lp5036@30`, `lp5036@32`, `lp5036@33`
  - `is31fl3246@30`, `is31fl3246@32`, `is31fl3246@33`
  - `aw21036@34`, `aw21036@37`, `aw21036@35`

`cheesecake_hwfixup.ko` defaults to audio-only (`ring=none`) so it never pokes unverified chips on
unknown boards. To enable the ring and clock display on your unit without touching `boot_b`, write
your unit's node list to `/data/techo5-linux/hwfixup.args` (loaded automatically by `boot.sh`):

```sh
# Example for LP5036 ring (0x31) + AW21036 clock display (0x34, 0x37, 0x35):
cat > /data/techo5-linux/hwfixup.args << 'EOF'
nodes=/soc/i2c@11007000/max98396@38|/soc/i2c@11007000/tas2764@3e,/soc/i2c@11008000/tlv320adc5140@4c|/soc/i2c@11008000/ak5704@10,/soc/i2c@10019100/lp5036@31,/soc/i2c@10019100/aw21036@34,/soc/i2c@10019100/aw21036@37,/soc/i2c@10019100/aw21036@35
EOF
```

`aw21036@34` (or `lp5036@30` / `is31fl3246@30`) must appear before `frame_1` and `frame_2` because
`frame_0`'s DT node owns `vled-supply` (`disp_power`) and `enable-gpio` (GPIO 63).

#### Using the 5×21 clock display from Home Assistant

Once `/sys/class/leds/*:frame_{0,1,2}` are present, `echod`'s `clockmatrix` component starts
automatically and exposes native ESPHome controls on your Echo Dot device:

- **Entities:**
  - `switch.<device>_clock_display` — display on/off
  - `switch.<device>_clock_display_auto_brightness` — auto-dimming from the built-in TSL2540 room light sensor
  - `number.<device>_clock_display_brightness` — manual brightness (`1`–`255`)
  - `text.<device>_clock_display_text` — persistent text (empty = live `HH:MM` clock; ≤ 21 px wide is centered statically, longer text scrolls smoothly)
- **Hardware indicators:** Timer LED (LED 105) and Alarm LED (LED 106) light automatically whenever a TECHO5 timer or alarm is active.
- **Actions (for automations & scripts):**
  ```yaml
  action: esphome.<device>_display_text
  data:
    text: "21.5°C"   # or e.g. "WASHER DONE!" (scrolls automatically)
    seconds: 15      # automatically returns to the clock after 15 s (0 = persistent)
  ```
  ```yaml
  action: esphome.<device>_display_clear
  ```
- Settings persist across reboots in `/data/misc/echolocal/clockmatrix.json`.

#### Customizing the bottom LED ring color / animation

In Home Assistant:
- Set **`select.<device>_assistant_1_wake_word_effect`** to e.g. `Rainbow`, `Rainbow Chase`, `Pulse`, `Aurora`, etc.
- To change the static color used by single-color effects (`Pulse`, etc.) while keeping the ring off when idle: turn on `light.<device>_ring_led_ring`, pick your RGB color, and turn it off again — `echod` remembers the color across reboots.

### 6. Boot TECHO5 by default (optional)

Without this, every power cycle boots Fire OS unless Volume-Up is held. With it, TECHO5 boots by
default and **holding Volume-Up at power-on boots Fire OS (Slot A)**:

```sh
python3 tools/cheesecake-boot-default.py --serial <serial> techo5
```

> [!WARNING]
> **Read `tools/cheesecake-boot-default.py`'s docstring before running this.** It rewrites slot A's
> U-Boot (`uboot_a`). Requires `llvm-mc`, `ld.lld` and `llvm-objcopy` (LLVM). Run
> `cheesecake-boot-default.py fireos` to revert. If you boot back into Fire OS later, keep it
> disconnected from Wi-Fi so Amazon does not pull an OTA update.

## License

MIT (see `LICENSE`), except `tools/linux/cheesecake-hwfixup/`, which is GPL-2.0 (see `NOTICE.md`).
