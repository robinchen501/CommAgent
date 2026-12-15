#!/bin/bash
# Never pass --run. Simulate ps output to check both positive and negative cases.
set -eu
cd "$(dirname "$0")"
ps() { [[ "$FAKE" != fail ]] || return 1; echo "$FAKE"; }
export -f ps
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
echo '6 guard tests passed'
