# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Derive and publish a rootfs from its verified parent archive."""
import argparse
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

from rootfs_layers import ROOT, artifact_root, digest, publish_rootfs, read_rootfs, release_version
from build_identity import identity
from rootfs_tree import export_tar, extract_base, validate_target


def build_layer(description, parent, parent_profile, output, profile, configure, sources, add_arguments=None):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--artifacts-root', type=Path, help='Override the parent of the version directories')
    if add_arguments is not None:
        add_arguments(parser)
    args = parser.parse_args()
    try:
        version = release_version()
        artifacts = artifact_root(args.artifacts_root)
        archive, manifest = read_rootfs(artifacts / parent, parent_profile, version)
        inputs = {path.relative_to(ROOT).as_posix(): digest(path) for path in (
            Path(sys.argv[0]).resolve(), Path(__file__).resolve(), *sources,
        )}
        mode = manifest.get('build_mode')
        if mode and identity(ROOT, mode)['source_revision'] != manifest.get('source_revision'):
            raise ValueError('The versioned parent archive belongs to another source revision')
        destination = artifacts / output
        if destination.exists() or destination.is_symlink():
            raise ValueError(f'Artifact directory already exists: {destination}')
        with tempfile.TemporaryDirectory(prefix=f'build-{output}-', dir=artifacts) as directory:
            work = Path(directory)
            target = work / 'target'
            target.mkdir()
            extract_base(archive, target, preserve_modes=True)
            metadata = configure(target, args)
            validate_target(target, manifest['packages'], linux_base=profile == 'k2-linux-base')
            result = work / 'rootfs.tar'
            export_tar(target, result)
            parent_digest = manifest['artifacts']['rootfs.tar']['sha256']
            manifest = dict(manifest, profile=profile, inputs={**manifest.get('inputs', {}), **inputs},
                            parent_rootfs_sha256=parent_digest, **metadata)
            publish_rootfs(result, manifest, destination, version)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        parser.exit(1, f'{output} build failed: {error}\n')
    print(f'{output} rootfs: {destination}')
