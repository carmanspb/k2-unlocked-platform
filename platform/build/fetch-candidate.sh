#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
# Fetch a trusted prior build once, only when a layer cache misses.
set -euo pipefail
mkdir -p work/ci
if [[ -e work/ci/candidate-checked || -d work/ci/candidate ]]; then
  exit 0
fi
touch work/ci/candidate-checked
workflows=(develop-build.yml)
if [[ "${K2_CANDIDATE_CHANNEL:-development}" == release ]]; then
  workflows=(pre-promotion.yml develop-build.yml)
fi
for workflow in "${workflows[@]}"; do
  run_id=$(gh run list --workflow "$workflow" --branch develop --status success \
    --limit 1 --json databaseId --jq '.[0].databaseId // empty' || true)
  if [[ -z "$run_id" ]]; then
    continue
  fi
  download=$(mktemp -d work/ci/candidate-download.XXXXXX)
  if gh run download "$run_id" --name platform-artifacts --dir "$download"; then
    mv "$download" work/ci/candidate
    exit 0
  fi
done
echo "Verified candidate artifacts unavailable. Using layer caches or rebuilding."
