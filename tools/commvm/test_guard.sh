#!/bin/bash
# Never pass --run. Simulate ps output to check both positive and negative cases.
set -eu
cd "$(dirname "$0")"
ps() { [[ "$FAKE" != fail ]] || return 1; echo "$FAKE"; }
lsof() { [[ "${BUSY_PORT:-}" == "$1" ]]; }
export -f ps lsof
case_check() {
 local code=0
 FAKE="$1" bash smoke.sh >/dev/null 2>&1 || code=$?
 [[ "$code" == "$2" ]] || { echo "expected $2 got $code"; exit 1; }
}
case_check '/sdk/qemu-system-aarch64 -avd other' 2
case_check '/sdk/emulator/emulator -avd other' 2
case_check 'python ptt_to_codex.py' 2
case_check 'fail' 1
case_check '' 1
case_check '/usr/bin/login' 0
COMMVM_PRESET=lean case_check '/usr/bin/login' 0
COMMVM_PRESET=lean case_check '/sdk/qemu-system-aarch64' 2
COMMVM_PRESET=invalid case_check '/usr/bin/login' 1
BUSY_PORT=-nPiTCP:5059 case_check '/usr/bin/login' 1
echo '10 guard tests passed'
