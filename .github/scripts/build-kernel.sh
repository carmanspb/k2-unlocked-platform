#!/usr/bin/env bash
set -euo pipefail
source .github/scripts/host-tools.sh
ensure_packages gcc-arm-linux-gnueabihf flex bison bc libelf-dev libssl-dev kmod
python3 kernel/build/build-kernel.py --shared --fetch --output work/ci/kernel --jobs "$(nproc)"
python3 -m venv work/ci/audit
work/ci/audit/bin/pip --cache-dir work/ci/downloads/pip install unicorn==2.1.4
release=$(cat work/ci/kernel/build/include/config/kernel.release)
work/ci/audit/bin/python kernel/tests/audit-shared-boot.py \
  --image "kernel/artifacts/$release/$release.img" \
  --compressed-elf work/ci/kernel/build/arch/arm/boot/compressed/vmlinux
rm -r work/ci/kernel work/ci/audit
