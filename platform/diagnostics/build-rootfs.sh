#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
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
import tarfile

sys.path.insert(0, sys.argv[1])
import prepare

base, kernel = map(Path, sys.argv[2:])
prepare.pack_kernel(kernel)
for path, expected in (
    (base / 'rootfs.tar', json.loads((base / 'manifest.json').read_text())['artifacts']['rootfs.tar']['sha256']),
    (kernel / 'modules.tar', json.loads((kernel / 'manifest.json').read_text())['files']['modules.tar']),
):
    prepare.trial.require(prepare.trial.sha256(path) == expected, 'Artifact digest differs: ' + str(path))
with tarfile.open(base / 'rootfs.tar') as archive:
    members = {item.name: item for item in archive}
    for member in ('usr/libexec/k2-unlocked/provision-settings',
                   'usr/libexec/k2-unlocked/storage-prepare', 'etc/init.d/k2-storage',
                   'etc/k2-unlocked/default-root.sha512'):
        entry = members.get(member)
        prepare.trial.require(entry is not None and entry.isfile(),
                              'This diagnostic requires a legacy Platform archive with ' + member)
PY
tree=$scratch/root
mkdir -p "$tree/usr/libexec/k2-unlocked"
install -m 0755 "$tools/storage-activate" "$tools/wifi-activate" "$tree/usr/libexec/k2-unlocked/"
tar --extract --no-same-owner -pf "$kernel/modules.tar" -C "$tree"
tar --create --file="$scratch/developer.tar" --numeric-owner --owner=0 --group=0 -C "$tree" \
    lib/modules usr/libexec/k2-unlocked/storage-activate usr/libexec/k2-unlocked/wifi-activate
cp -- "$base/rootfs.tar" "$scratch/rootfs.tar"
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
