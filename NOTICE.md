This repository builds on the work of other open-source projects.

[HuskerMinion/techo5-dot](https://github.com/HuskerMinion/techo5-dot) (MIT) and
[HuskerMinion/techo5](https://github.com/HuskerMinion/techo5) (MIT)
  Every file here is adapted from techo5-dot's existing Echo Dot 5th gen (cannoli) support
  (`tools/install-cannoli.py`, `tools/linux/build-cannoli-image.py`, `tools/linux/init-cannoli`,
  `tools/linux/cannoli-kernel.sh`, `tools/linux/build-cannoli-hwfixup.sh`,
  `tools/linux/cannoli-hwfixup/cannoli_hwfixup.c`, `tools/cannoli-boot-default.py`), renamed and
  changed where cheesecake differs from cannoli. `tools/techo5lib.py`, `tools/install-dot.py` and
  `tools/linux/build-dot-rootfs.py`, which these tools import, are not copied here: clone techo5-dot
  alongside this repository (see README.md).

[Gamer92000/firebreak](https://github.com/Gamer92000/firebreak) (BSD-2-Clause, a fork of
[bboe/firebreak](https://github.com/bboe/firebreak))
  The `unlock --device cheesecake` route this repository's installer depends on, and
  `firebreak/assets/cheesecake/uboot_buttons.S` and `root-a.json`: the button hook
  `tools/cheesecake-boot-default.py` reassembles and repatches, with its own marker and the I2C bus
  and register it reads unchanged, and the `BUTTONS`, `LOADED` and `STOCK_FUNCS` constants it is
  planted and linked with, read from firebreak's own `root-a.json` and `tests/test_cheesecake.py`.

[Gamer92000/echo-dot-assist](https://github.com/Gamer92000/echo-dot-assist), issue
[#253](https://github.com/Gamer92000/echo-dot-assist/issues/253)
  Early cheesecake hardware research (the AK5704/TLV320ADC5140 microphone converter and
  MAX98396/TAS2764 amplifier at the same I2C addresses as cannoli's, and the clock display's LED
  driver chips) that this repository's `tools/linux/build-cheesecake-image.py` and
  `tools/linux/cheesecake-hwfixup/cheesecake_hwfixup.c` build on, credited there to denizkoekden and
  chrisbraucker. Treat unverified claims in that issue's comments with more care than the hardware
  facts: not every comment there was itself verified against real hardware or code before this
  repository's own, independent confirmation (see README.md, Status).

`tools/linux/cheesecake-hwfixup/cheesecake_hwfixup.c`, `Kbuild` and `ring_id.h` are
`cannoli_hwfixup.c` and its files from techo5-dot, GPL-2.0 (see their own SPDX header), with cannoli's
node paths kept (confirmed identical on a live cheesecake unit's device tree) and the ring disabled by
default (cheesecake's clock display is not characterized).
