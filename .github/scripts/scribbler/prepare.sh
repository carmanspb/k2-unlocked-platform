#!/usr/bin/env bash
set -euo pipefail
src=$(dirname "$(realpath "$0")")
mkdir -p work/ci/scribbler/initramfs/dev
cd work/ci/scribbler
arm-linux-gnueabihf-gcc -Wall -Wextra -Werror -Os -static "$src/capture.c" -o initramfs/init
(cd initramfs && printf '%s\n' dev init | cpio --quiet -o -H newc --owner=0:0) > capture.cpio
arm-linux-gnueabihf-as fork/tools/k2-kernel/entry.S -o entry.o
arm-linux-gnueabihf-objcopy -O binary entry.o stub
image=scribbler-0.1.31-x86_64.AppImage
if [[ ! -f "$image" ]]; then
    curl -fSL --retry 3 "https://github.com/destinal/scribbler/releases/download/v0.1.31/$image" -o "$image"
fi
echo "77528cb15e5e33c9ec917b7164b77da39ec72dde5a489207edcce00060f9e34f  $image" | sha256sum -c -
chmod +x "$image"
"./$image" --appimage-extract 'usr/*' > extract.log
squashfs-root/usr/bin/qemu/qemu-system-arm --version
