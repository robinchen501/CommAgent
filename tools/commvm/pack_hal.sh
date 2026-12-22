#!/bin/bash
# Build a source-only archive from a fixed list of tracked files.
set -euo pipefail
cd "$(dirname "$0")"
out=$(mktemp -d "${TMPDIR:-/tmp}/commvm-kit.XXXXXX")
git archive --format=tar.gz --output="$out/hal.tar.gz" HEAD run_hal.sh build_hal.sh verify_hal.py hal_candidate.py recovery.inc test_recovery.cpp linux_stage.sh
cd "$out"
shasum -a 256 hal.tar.gz > hal.tar.gz.sha256
shasum -a 256 -c hal.tar.gz.sha256
echo "$out"
