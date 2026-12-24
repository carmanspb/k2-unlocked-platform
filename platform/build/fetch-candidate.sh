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
# A successful docs-only run carries a verified status without uploading a new artifact.
# Start with the retained artifacts, then validate the originating workflow before use.
repository="repos/$GITHUB_REPOSITORY"
source_sha=$(git rev-parse HEAD)
runs=$(gh api --paginate "$repository/actions/artifacts?name=platform-artifacts&per_page=100" \
  --jq '.artifacts[] | select(.expired == false and .workflow_run.head_branch == "develop") |
        .workflow_run | [.id, .head_sha] | @tsv' || true)
# Try the selected commit first. Older outputs still need to pass layer fingerprint checks.
ordered_runs=$(awk -v sha="$source_sha" '
  NF && !seen[$1]++ {
    if ($2 == sha) print $1
    else older[++count] = $1
  }
  END { for (i = 1; i <= count; i++) print older[i] }
' <<< "$runs")
while read -r run_id; do
  [[ -n "$run_id" ]] || continue
  path=$(gh api "$repository/actions/runs/$run_id" --jq '
    select(.conclusion == "success" and .head_branch == "develop"
           and .head_repository.id == .repository.id
           and (.event == "push" or .event == "workflow_dispatch")) | .path' || true)
  for workflow in "${workflows[@]}"; do
    if [[ "$path" != ".github/workflows/$workflow" ]]; then
      continue
    fi
    download=$(mktemp -d work/ci/candidate-download.XXXXXX)
    if gh run download "$run_id" --name platform-artifacts --dir "$download"; then
      mv "$download" work/ci/candidate
      exit 0
    fi
    rmdir "$download" 2>/dev/null || true
    break
  done
done <<< "$ordered_runs"
echo "Verified candidate artifacts unavailable. Using layer caches or rebuilding."
