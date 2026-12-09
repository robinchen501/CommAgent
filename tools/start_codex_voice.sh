#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
exec .ptt-runtime/venv/bin/python -u tools/ptt_to_codex.py "$@"
