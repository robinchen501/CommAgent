#!/bin/bash
# Run once from the verified kit. Resume with sync or build after diagnosis.
set -eo pipefail
umask 077
kit=$(cd "$(dirname "$0")" && pwd)
root=${1:?usage: run_hal.sh /data/commvm [fresh|sync|build]}
mode=${2:-fresh}
[[ $root == /* && $root != / && $root != *[[:space:]]* ]] || exit 2
case "$mode" in
 fresh) [[ ! -e $root/tree ]] || { echo 'Existing tree: select resume stage'; exit 2; } ;;
 sync|build) test -f "$root/tree/.commvm-lab" ;;
 *) exit 2 ;;
esac
mkdir -p "$root"
exec 9>"$root/.hal.lock"
flock -n 9 || { echo 'Another HAL job holds the lock'; exit 1; }
export HOME="$root/home"
mkdir -p "$HOME"
export REPO_URL=https://mirrors.tuna.tsinghua.edu.cn/git/git-repo
export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=user.name GIT_CONFIG_VALUE_0=CommVM
export GIT_CONFIG_KEY_1=user.email GIT_CONFIG_VALUE_1=build@localhost.invalid
export GIT_TERMINAL_PROMPT=0
export REPO_NO_INTERACTIVE=1
export PYTHONDONTWRITEBYTECODE=1
export TMPDIR="$root/tmp"
mkdir -p "$TMPDIR"
trap 'echo "exit=$? elapsed=${SECONDS}s"' EXIT
stage() {
    echo "stage=$1 elapsed=${SECONDS}s"
    df -h "$root"
    bash "$kit/linux_stage.sh" "$1" "$root" </dev/null
}
if [[ $mode == fresh ]]; then
    stage check
    stage probe
fi
if [[ $mode != build ]]; then stage sync; fi
stage build
