#!/usr/bin/env bash
set -euo pipefail
source .github/scripts/host-tools.sh
ensure_packages proot qemu-user
tools=(--proot "$(command -v proot)" --qemu "$(command -v qemu-arm)")
downloads=work/ci/downloads
wheelhouse="$downloads/wheelhouse"
alpine=(python3 platform/build/build-alpine.py --cache "$downloads/alpine" --fetch "${tools[@]}")
if [[ ! -f "$wheelhouse/manifest.json" ]]; then
  "${alpine[@]}" --output work/ci/apk-bootstrap
  python3 platform/build/build-component-wheels.py "${tools[@]}" --fetch \
    --base-target work/ci/apk-bootstrap/target --apk-cache "$downloads/wheel-apks" \
    --python-cache "$downloads/python-inputs" --output work/ci/wheel-build
  mv work/ci/wheel-build/wheels "$wheelhouse"
  rm -r work/ci/apk-bootstrap work/ci/wheel-build
fi
"${alpine[@]}" --output work/ci/alpine --wheelhouse "$wheelhouse"
rm -r work/ci/alpine
