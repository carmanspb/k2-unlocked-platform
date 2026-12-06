#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
set -euo pipefail
source platform/build/host-tools.sh
ensure_packages gcc-arm-linux-gnueabihf flex bison bc libelf-dev libssl-dev kmod
python3 kernel/build/build-kernel.py --shared --fetch --output work/ci/kernel --jobs "$(nproc)"
python3 -m venv work/ci/audit
work/ci/audit/bin/pip --cache-dir work/ci/downloads/pip install unicorn==2.1.4
release=$(cat work/ci/kernel/build/include/config/kernel.release)
work/ci/audit/bin/python kernel/tests/audit-shared-boot.py \
  --image "kernel/artifacts/$release/$release.img" \
  --compressed-elf work/ci/kernel/build/arch/arm/boot/compressed/vmlinux
rm -r work/ci/kernel work/ci/audit
