#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
set -eu
umask 077
if [ "$#" -ne 3 ]; then
    echo 'Usage: build-rootfs.sh BASE_ARTIFACTS KERNEL_ARTIFACTS NEW_ROOTFS_EXT4' >&2
    exit 64
fi
base=$1
kernel=$2
output=$3
tools=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
[ ! -e "$output" ] && [ ! -L "$output" ] || exit 1
scratch=$(mktemp -d)
image=$(mktemp -- "${output}.XXXXXX")
trap 'rm -rf -- "$scratch"; rm -f -- "$image"' EXIT
python3 -B - "$tools" "$base" "$kernel" <<'PY'
import json
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
import prepare

base, kernel = map(Path, sys.argv[2:])
prepare.pack_kernel(kernel)
for path, expected in (
    (base / 'rootfs.tar', json.loads((base / 'manifest.json').read_text())['artifacts']['rootfs.tar']['sha256']),
    (kernel / 'modules.tar', json.loads((kernel / 'manifest.json').read_text())['files']['modules.tar']),
):
    prepare.trial.require(prepare.trial.sha256(path) == expected, 'Artifact digest differs: ' + str(path))
PY
tree=$scratch/root
mkdir -p "$tree/usr/libexec/k2-unlocked"
install -m 0755 "$tools/storage-activate" "$tools/wifi-activate" "$tree/usr/libexec/k2-unlocked/"
install -m 0755 "$tools/../../services/platform/storage-prepare" "$tree/usr/libexec/k2-unlocked/"
seed=$tree/etc/k2-unlocked/developer
install -d -m 0700 "$seed"
printf 'k2-developer\n' >"$seed/hostname"
printf '2\n' >"$seed/schema"
printf '%s\n' '$6$K2DeveloperBase$Uu9Kqfu3Lg5gJO0PSBLelHQ3zPaq4yDPJ/QbBwHUY8I6Vpk/AZDt2rVqTuw6XwYnz/S90.SXqzsd2Wbh4Z24V1' >"$seed/default-root.sha512"
tar --extract --no-same-owner -pf "$kernel/modules.tar" -C "$tree"
tar --create --file="$scratch/developer.tar" --numeric-owner --owner=0 --group=0 -C "$tree" \
    lib/modules usr/libexec/k2-unlocked/storage-activate usr/libexec/k2-unlocked/wifi-activate \
    usr/libexec/k2-unlocked/storage-prepare etc/k2-unlocked/developer
cp -- "$base/rootfs.tar" "$scratch/rootfs.tar"
tar --delete --file="$scratch/rootfs.tar" usr/libexec/k2-unlocked/storage-prepare
tar --concatenate --file="$scratch/rootfs.tar" "$scratch/developer.tar"
truncate -s 300M "$image"
mke2fs -q -F -t ext4 -m 0 -d "$scratch/rootfs.tar" "$image"
python3 -B - "$tools" "$kernel" "$image" <<'PY'
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
import prepare

_, release, slot = prepare.pack_kernel(Path(sys.argv[2]))
prepare.inspect_rootfs(Path(sys.argv[3]), release, slot)
PY
ln -T -- "$image" "$output"
