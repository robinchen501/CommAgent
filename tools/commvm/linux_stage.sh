#!/bin/bash
# Run from the kit, with an absolute, dedicated data-disk directory.
set -eo pipefail
kit=$(cd "$(dirname "$0")" && pwd)
root=${2:?usage: linux_stage.sh check|probe|sync|build /data/commvm}
[[ $root == /* && $root != / && $root != *[[:space:]]* ]] || exit 2
tag=android-15.0.0_r1
rev=bf456f45b33733b943cbd32bc8f8967240232963
mirror=https://mirrors.tuna.tsinghua.edu.cn/git/AOSP
verify() {
 [[ $(git -C "$1" rev-parse HEAD) == "$rev" ]] || { echo 'Unexpected goldfish commit'; exit 1; }
 python3 -B "$kit/verify_hal.py" "$1/audio" "$(mktemp -d)/candidate.patch"
}
case "$1" in
check)
 [[ $(uname -sm) == 'Linux x86_64' ]] || exit 2
 python3 - "$root" <<'PY'
import os, sys, tempfile, pathlib
p = pathlib.Path(sys.argv[1])
if not p.exists(): p = p.parent
fs = os.statvfs(p)
disk = fs.f_bavail * fs.f_frsize
mem = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
for f in ('/sys/fs/cgroup/memory.max','/sys/fs/cgroup/memory/memory.limit_in_bytes'):
    if os.path.isfile(f):
        v = pathlib.Path(f).read_text().strip()
        if v.isdigit(): mem = min(mem,int(v))
print('Available disk GB',disk//10**9,'memory ceiling GB',mem//10**9)
if disk < 400*10**9 or mem < 56*10**9: sys.exit('Insufficient experimental resources')
if mem < 64*10**9: print('Below 64 GB recommendation. Limited parallelism, OOM possible.')
with tempfile.TemporaryDirectory(dir=p) as d:
    a=pathlib.Path(d)/'a'
    a.write_text("#!/bin/sh\nexit 0\n")
    a.chmod(0o700)
    import subprocess
    subprocess.run([str(a)], check=True)
    if a.with_name('A').exists(): sys.exit('Case-sensitive disk needed')
PY
 for cmd in git repo file clang++ readelf make; do command -v "$cmd" || exit 1; done
 git ls-remote --exit-code "$mirror/platform/manifest" "refs/tags/$tag"
 ;;
probe)
 mkdir -p "$root"
 if [[ ! -e $root/probe ]]; then
   git clone --depth 1 --single-branch -b "$tag" "$mirror/device/generic/goldfish" "$root/probe"
 fi
 verify "$root/probe"
 ;;
sync)
 if [[ ! -f $root/tree/.commvm-lab ]]; then bash "$kit/linux_stage.sh" check "$root"; fi
 verify "$root/probe"
 cd "$root"
 if [[ ! -e tree ]]; then mkdir tree; touch tree/.commvm-lab; fi
 test -f tree/.commvm-lab
 cd tree
 repo init -u "$mirror/platform/manifest" -b "$tag" --depth=1
 repo sync -c -j4 --fail-fast device/generic/goldfish
 verify "$PWD/device/generic/goldfish"
 repo sync -c -j4 --fail-fast
 ;;
build)
 cd "$root/tree"
 test -f .commvm-lab
 verify "$PWD/device/generic/goldfish"
 source build/envsetup.sh
 lunch sdk_phone64_arm64-trunk_staging-userdebug
 bash "$kit/build_hal.sh"
 ;;
*) exit 2 ;;
esac
