#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
set -euo pipefail

tool=.github/scripts/alpine_inputs.py
image="ghcr.io/${GITHUB_REPOSITORY,,}/alpine-inputs:$(python3 "$tool" key)"
tmp=$(mktemp -d)
container=
cleanup() {
  if [[ -n $container ]]; then docker rm "$container" >/dev/null || true; fi
  rm -rf "$tmp"
}
trap cleanup EXIT
export DOCKER_CONFIG="$tmp/auth"
mkdir "$DOCKER_CONFIG"
echo "Alpine input snapshot: $image"
if ! docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin <<< "$GH_TOKEN"; then
  [[ $1 == restore ]] || exit 1
  echo "::warning::Registry login failed. Using normal pinned downloads."
  exit 0
fi
unset GH_TOKEN
case "$1" in
  collect)
    mkdir "$tmp/context"
    python3 "$tool" collect --snapshot "$tmp/context/blobs"
    docker build --network=none --label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" \
      -t "$image" -f - "$tmp/context" <<'DOCKER'
FROM scratch
COPY blobs /blobs
DOCKER
    docker push "$image"
    ;;
  restore|verify)
    if ! docker pull "$image"; then
      [[ $1 == restore ]] || exit 1
      echo "::warning::Snapshot unavailable. Using normal pinned downloads."
      exit 0
    fi
    container=$(docker create "$image" /unused)
    docker cp "$container:/blobs" "$tmp/blobs"
    python3 "$tool" restore --snapshot "$tmp/blobs"
    ;;
  *) exit 2 ;;
esac
