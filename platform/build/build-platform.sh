#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
set -euo pipefail
toolchain=armv7-eabihf--musl--stable-2024.05-1
archive="work/ci/downloads/$toolchain.tar.xz"
mkdir -p work/ci/downloads
if [[ ! -f "$archive" ]]; then
  curl --fail --location --retry 3 \
    "https://toolchains.bootlin.com/downloads/releases/toolchains/armv7-eabihf/tarballs/$toolchain.tar.xz" \
    -o "$archive.part"
  mv "$archive.part" "$archive"
fi
printf '%s  %s\n' 5b34157a4c9f53064002f12f57c42836cd551c591a4be6a99b3ee201add506aa "$archive" | sha256sum -c -
tar -xJf "$archive" -C work/ci
if [[ "${1:-}" == --toolchain-only ]]; then
  exit 0
fi
python3 platform/build/build-platform.py --services-package "$1" --cc "work/ci/$toolchain/bin/arm-buildroot-linux-musleabihf-gcc"
