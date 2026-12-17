#!/bin/bash
# build-cheesecake-hwfixup.sh — cheesecake_hwfixup.ko for the Echo Dot with Clock's (5th gen, cheesecake)
# stock 5.4.86 kernel: the amplifier and microphone converter U-Boot leaves disabled on a slot-B boot
# (cheesecake-hwfixup/cheesecake_hwfixup.c, adapted from cannoli's - same I2C node paths, confirmed live
# on a running unit's /proc/device-tree, 2026-12-17). No ring/display support: left at "none" by default
# (cheesecake-hwfixup/cheesecake_hwfixup.c). Run inside WSL/Linux; no root.
#
#   FILL=<6.5.5.5 Clock drop>/kernel/mediatek/5.4 GENERIC_FILL=<a Linux kernel source/headers tree> \
#       tools/linux/build-cheesecake-hwfixup.sh \
#       <6.5.7.1 Clock drop>/platform.tar <stock boot.img> <stock module>...
#
# Built against the checked tree (cheesecake-kernel.sh: Amazon's 6.5.7.1 Clock drop with the shipped
# kernel's own config, plain GCC with GCC 4.9's attributes): its CRCs are the ones that tree's types
# give, and each is compared with the shipped kernel's, so the module's structs are proven the kernel's
# own. Environment as cheesecake-kernel.sh, plus GENERIC_FILL (default: none): neither of Amazon's Clock
# drops ships scripts/config at all (not just trimmed) - it is upstream Linux host tooling, not Amazon's
# own kernel code, so a copy from any reasonably recent Linux kernel tree is fine. scripts/dtc/dtc (also
# missing) is not rebuilt from source at all - a prebuilt system `dtc` stands in, since it is a plain
# host tool this build never actually runs (no .dtb is built here, vmlinux and modules only) and a
# version-mismatched scripts/dtc/*.c from GENERIC_FILL previously broke the link
# ("undefined reference to dtb_ld32"). OUTDIR defaults to build/cheesecake-hwfixup.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
PLATFORM=${1:?usage: $0 <platform.tar> <stock boot.img> <stock module>...}
BOOTIMG=${2:?usage: $0 <platform.tar> <stock boot.img> <stock module>...}
shift 2
STOCK_MODULES=("$@")
OUTDIR=${OUTDIR:-$(cd "$HERE/../.." && pwd)/build/cheesecake-hwfixup}
. "$HERE/cheesecake-kernel.sh"
cheesecake_init
cheesecake_tree
# Only scripts/config itself (never scripts/dtc/*: those are source files of a specific dtc vintage,
# and a newer tree's mismatch broke the link - "undefined reference to dtb_ld32" etc.). dtc is a plain
# host tool, so a prebuilt system binary stands in for it below instead of building it from source.
if [ -n "${GENERIC_FILL:-}" ] && [ ! -x "$SRC/scripts/config" ]; then
	[ -f "$GENERIC_FILL/scripts/config" ] || { echo "no scripts/config in GENERIC_FILL=$GENERIC_FILL" >&2; exit 1; }
	cp "$GENERIC_FILL/scripts/config" "$SRC/scripts/config"
	chmod 755 "$SRC/scripts/config"
	echo "generic-filled scripts/config from $GENERIC_FILL (upstream Linux tooling, not Amazon's own kernel code)"
fi
[ -x "$SRC/scripts/config" ] || { echo "no $SRC/scripts/config: set GENERIC_FILL to a Linux kernel tree that has it" >&2; exit 1; }
# scripts/dtc/dtc itself: a prebuilt system dtc stands in (DTC below), skipping the scripts_dtc build
# entirely rather than compiling mismatched dtc sources. We build no .dtb here (vmlinux and modules
# only), so dtc never actually runs; it only has to exist for the Makefile's dependency.
mkdir -p "$SRC/scripts/dtc"
command -v dtc >/dev/null || { echo "no system dtc; install device-tree-compiler" >&2; exit 1; }
cp "$(command -v dtc)" "$SRC/scripts/dtc/dtc"
chmod 755 "$SRC/scripts/dtc/dtc"
cat > "$SRC/scripts/dtc/Makefile" <<'EOF'
# No-op: scripts/dtc/dtc is a prebuilt system binary placed here directly (build-cheesecake-hwfixup.sh),
# not built from source. Satisfies the parent Makefile's recursive $(MAKE) -C scripts/dtc only.
.DEFAULT_GOAL := all
all clean:
	@:
EOF
cheesecake_config
cheesecake_build

M=$WORK/hwfixup
rm -rf "$M"; mkdir -p "$M"
cp "$HERE/cheesecake-hwfixup/cheesecake_hwfixup.c" "$HERE/cheesecake-hwfixup/ring_id.h" "$HERE/cheesecake-hwfixup/Kbuild" "$M/"
cheesecake_ext "$M"
[ -f "$M/cheesecake_hwfixup.ko" ] || { echo "no module built" >&2; exit 1; }

rm -rf "$OUTDIR"; mkdir -p "$OUTDIR"
cp "$M/cheesecake_hwfixup.ko" "$OUTDIR/"
"${CROSS_COMPILE}strip" --strip-debug "$OUTDIR/cheesecake_hwfixup.ko"
cheesecake_check_imports "$OUTDIR"
cheesecake_check_vermagic "$OUTDIR"
sha256sum "$OUTDIR/cheesecake_hwfixup.ko"
