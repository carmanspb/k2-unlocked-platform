#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Source: https://github.com/carmanspb/k2-unlocked-platform
# Supply the pinned git checkout, prepared kernel object directory and output.
set -eu
[ "$#" -eq 3 ] || { echo "usage: $0 SOURCE KERNEL_BUILD OUTPUT" >&2; exit 2; }
rev=d0b8883ce132d1d80b81ba1677a62ddf1f1d2cd9
tree=src/SDIO/driver_fw/driver/aic8800
release=$(cat "$2/include/config/kernel.release")
case "$release" in 6.18.66-k2unlocked-*) ;; *) exit 1 ;; esac
grep -qx CONFIG_ARM=y "$2/.config"
grep -qx CONFIG_CFG80211=m "$2/.config"
test -s "$2/Module.symvers"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git -C "$1" archive "$rev:$tree" > "$work/source.tar"
tar -xf "$work/source.tar" -C "$work"
patch -d "$work" -p1 --batch --fuzz=0 < "$(dirname "$0")/linux-6.18.patch"
# Kbuild maps the external module directory by default, but header
# __FILE__ strings still contain the absolute kernel source directory.
kernel_source=$(readlink -f "$2/source")
kernel_build=$(readlink -f "$2")
test -f "$kernel_source/Makefile"
make -C "$2" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- RUSTC=/bin/false M="$work" \
    KCFLAGS="-ffile-prefix-map=$kernel_source/= -ffile-prefix-map=$kernel_build/=" \
    CONFIG_AIC8800_BTLPM_SUPPORT=n CONFIG_USE_FW_REQUEST=y modules
dest=$3/lib/modules/$release/extra
for name in aic8800_bsp aic8800_fdrv; do
    file=$work/$name/$name.ko
    strings "$file" | grep -F "vermagic=$release " | grep -q ARMv7
    for prefix in "$kernel_source" "$kernel_build" "$work"; do
        if strings "$file" | grep -Fq "$prefix/"; then
            echo "Absolute build path remains in $name" >&2
            exit 1
        fi
    done
    install -Dm644 "$file" "$dest/$name.ko"
done
