#!/usr/bin/env bash
set -euo pipefail
src=$(dirname "$(realpath "$0")")
mkdir -p work/ci/scribbler/initramfs/dev
cd work/ci/scribbler
arm-linux-gnueabihf-gcc -Wall -Wextra -Werror -Os -static "$src/capture.c" -o initramfs/init
(cd initramfs && printf '%s\n' dev init | cpio --quiet -o -H newc --owner=0:0) > capture.cpio
arm-linux-gnueabihf-as fork/tools/k2-kernel/entry.S -o entry.o
arm-linux-gnueabihf-objcopy -O binary entry.o stub
python3 -m unittest discover -s fork/tools/k2-kernel
SCRIBBLER_WORK="$PWD/arm" bash fork/build.sh k2-arm
arm/build-arm/qemu-system-arm --version
