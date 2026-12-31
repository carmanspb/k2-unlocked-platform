#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
set -euo pipefail
source platform/build/host-tools.sh
ensure_packages gcc-arm-linux-gnueabihf libc6-dev-armhf-cross flex bison bc libelf-dev libssl-dev kmod
aic=work/ci/aic-source
git init -q "$aic"
revision=$(sed -n 's/^rev=//p' kernel/external/aic8800/build.sh)
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
git -C "$aic" fetch --depth=1 https://github.com/radxa-pkg/aic8800.git "$revision"
python3 kernel/build/build-kernel.py --aic-source "$aic" --shared --fetch --output work/ci/kernel --jobs "$(nproc)"
python3 -m venv work/ci/audit
work/ci/audit/bin/pip --cache-dir work/ci/downloads/pip install unicorn==2.1.4
release=$(cat work/ci/kernel/build/include/config/kernel.release)
# Exercise the packed depmod index without loading ARM modules on the host.
audit_root=$(mktemp -d work/ci/kernel/modules.XXXXXXXX)
tar -xf "kernel/artifacts/$release/modules.tar" -C "$audit_root"
for device in C08D 0082; do
    plan=$(modprobe -d "$PWD/$audit_root" -S "$release" --show-depends "sdio:c07vC8A1d$device")
    [[ "$plan" == *aic8800_bsp.ko* && "$plan" == *aic8800_fdrv.ko* && "$plan" != *brcmfmac.ko* ]]
done
for device in C18D 0182; do
    plan=$(modprobe -d "$PWD/$audit_root" -S "$release" --show-depends "sdio:c07vC8A1d$device")
    [[ "$plan" == *aic8800_bsp.ko* && "$plan" != *aic8800_fdrv.ko* && "$plan" != *brcmfmac.ko* ]]
done
for device in A9BF A9A6; do
    plan=$(modprobe -d "$PWD/$audit_root" -S "$release" --show-depends "sdio:c00v02D0d$device")
    [[ "$plan" == *brcmfmac.ko* && "$plan" != *aic8800* ]]
done
work/ci/audit/bin/python kernel/tests/audit-shared-boot.py \
  --image "kernel/artifacts/$release/$release.img" \
  --compressed-elf work/ci/kernel/build/arch/arm/boot/compressed/vmlinux
rm -r "$aic" work/ci/kernel work/ci/audit
