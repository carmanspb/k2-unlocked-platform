#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
set -euo pipefail
source platform/build/host-tools.sh
ensure_packages proot qemu-user
tools=(--proot "$(command -v proot)" --qemu "$(command -v qemu-arm)")
downloads=work/ci/downloads
wheelhouse="$downloads/wheelhouse"
alpine=(python3 platform/build/build-alpine.py --cache "$downloads/alpine" --fetch "${tools[@]}")
if [[ ! -f "$wheelhouse/manifest.json" ]]; then
  "${alpine[@]}" --output work/ci/apk-bootstrap
  wheel_tools=("${tools[@]}")
  if [[ ${GITHUB_ACTIONS:-} == true ]]; then
    ensure_packages bubblewrap qemu-user-binfmt
    if ! grep -q '^flags:.*F' /proc/sys/fs/binfmt_misc/qemu-arm; then
      echo 'ARM wheel builds require the fixed QEMU ARM binfmt interpreter.' >&2
      exit 1
    fi
    wheel_tools+=(--bwrap "$(command -v bwrap)")
  fi
  python3 platform/build/build-component-wheels.py "${wheel_tools[@]}" --fetch \
    --base-target work/ci/apk-bootstrap/target --apk-cache "$downloads/wheel-apks" \
    --python-cache "$downloads/python-inputs" --output work/ci/wheel-build
  mv work/ci/wheel-build/wheels "$wheelhouse"
  rm -r work/ci/apk-bootstrap work/ci/wheel-build
fi
"${alpine[@]}" --output work/ci/alpine --wheelhouse "$wheelhouse"
rm -r work/ci/alpine
