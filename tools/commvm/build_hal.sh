#!/bin/bash
# Run in a disposable Android 15 source checkout after envsetup and lunch.
set -eo pipefail
[[ $(uname -sm) == "Linux x86_64" ]] || { echo "Requires x86_64 Linux Android build host" >&2; exit 2; }
: "${ANDROID_BUILD_TOP:?source build/envsetup.sh and select a product}"
: "${TARGET_PRODUCT:?select an emulator product}"
: "${ANDROID_PRODUCT_OUT:?missing product output}"
jobs=${COMMVM_JOBS:-6}
case "$jobs" in 3|6) ;; *) exit 2 ;; esac
src="$(cd "$(dirname "$0")" && pwd)"
cd "$ANDROID_BUILD_TOP"
audio=device/generic/goldfish/audio
mod=android.hardware.audio@7.1-impl.ranchu
test -x build/soong/soong_ui.bash
grep -Fq "name: \"$mod\"" "$audio/Android.bp"
test -z "$(git -C "$audio" status --porcelain -- primary_device.cpp talsa.cpp util.cpp device_port_source.cpp)"
work=$(mktemp -d)
PYTHONDONTWRITEBYTECODE=1 python3 "$src/verify_hal.py" "$PWD/$audio" "$work/input.patch"
git -C "$audio" apply -p5 "$work/input.patch"
trap 'git -C "$audio" apply -R -p5 "$work/input.patch"' EXIT
build/soong/soong_ui.bash --make-mode -j"$jobs" "$mod"
artifact="$ANDROID_PRODUCT_OUT/vendor/lib64/hw/$mod.so"
test -s "$artifact"
readelf -h "$artifact" | grep -E 'Machine:.*AArch64'
readelf -h "$artifact" | grep -E 'Type:.*DYN'
grep -aFq 'CommVMInputV1 rate=' "$artifact"
grep -aFq "CommVM capture failed" "$artifact"
sha256sum "$artifact"
