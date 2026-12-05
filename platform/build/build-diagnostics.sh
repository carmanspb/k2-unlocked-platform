#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
set -euo pipefail
source platform/build/host-tools.sh
ensure_packages bzip2 wget python3-pil squashfs-tools gcc-arm-linux-gnueabihf libc6-dev-armhf-cross qemu-user
archive=work/cache/busybox-1.37.0.tar.bz2
mkdir -p work/cache
if [[ ! -f "$archive" ]]; then
  wget -O "$archive.part" https://busybox.net/downloads/busybox-1.37.0.tar.bz2
  mv "$archive.part" "$archive"
fi
python3 compatibility-check/build/build-diagnostic-userspace.py \
  --archive "$archive" --output work/ci/diagnostic-build --jobs "$(nproc)"
qemu-arm work/ci/diagnostic-build/build/busybox ash -ec '[ "$((0x2 & 2))" -eq 2 ] && [ "$((0x600000 & 0x600000))" -eq 6291456 ]'
mkdir -p "$(dirname "$1")"
mv work/ci/diagnostic-build/artifacts "$1"
rm -r work/ci/diagnostic-build
