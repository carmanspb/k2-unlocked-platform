#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
# A documentation-only push inherits the result of its preceding develop build.
set -euo pipefail
[[ "$PREVIOUS_SHA" =~ ^[0-9a-f]{40}$ ]]
endpoint="repos/$GITHUB_REPOSITORY/commits/$PREVIOUS_SHA/status?per_page=100"
while true; do
  previous=$(gh api "$endpoint" --jq '[.statuses[] | select(.context == "platform/develop-build-verified")][0].state // "missing"')
  case "$previous" in
    success) echo "Reused verified build at $PREVIOUS_SHA"; exit 0 ;;
    error|failure) echo "Previous build at $PREVIOUS_SHA ended in $previous"; exit 1 ;;
    missing|pending) sleep 30 ;;
    *) echo "Unexpected previous build state: $previous"; exit 1 ;;
  esac
done
