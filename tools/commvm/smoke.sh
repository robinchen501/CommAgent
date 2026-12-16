#!/bin/bash
# Run only when no emulator or incoming PTT listener is active.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
lab="$(cd "${LAB:?set LAB to voice-lab}" && pwd)"
export ANDROID_HOME="$lab/api35/sdk" ANDROID_SDK_ROOT="$lab/api35/sdk"
export ANDROID_ADB_SERVER_PORT=5059 ADB_SERVER_SOCKET=tcp:127.0.0.1:5059
adb="$ANDROID_HOME/platform-tools/adb"
check_idle() {
 local procs
 procs=$(ps -axo comm=,args=) || return 1
 [[ -n "$procs" ]] || return 1
 if grep -Eq 'qemu-system-|/emulator/emulator |ptt_to_codex[.]py|scrcpy-server' <<<"$procs"; then
   echo "Busy: emulator or PTT listener present" >&2
   return 2
 fi
}
if [[ ${COMMVM_VERIFY_HAL:-0} == 1 && ${COMMVM_APP:-0} != 0 ]]; then exit 1; fi
cores=2
case "${COMMVM_PRESET:-custom}" in
 custom) ;;
 lean)
   cores=1
   export COMMVM_RAM=1536 COMMVM_LOWRAM=1 COMMVM_GPU=host COMMVM_NO_VULKAN=0
   echo 'lean: 1 vCPU, 1536 MiB, lowram, host, default Vulkan'
   ;;
 balanced)
   export COMMVM_RAM=2048 COMMVM_LOWRAM=1 COMMVM_GPU=host COMMVM_NO_VULKAN=0
   echo 'balanced: 2048 MiB, lowram, host, default Vulkan'
   ;;
 *) echo "unsupported preset" >&2; exit 1 ;;
esac
check_idle
for port in 5059 5588 5589; do
 if lsof -nPiTCP:$port -sTCP:LISTEN >/dev/null; then echo "port $port busy"; exit 1; fi
done
[[ ${1:-} == --run ]] || { echo "Idle, no launch requested"; exit 0; }
export ANDROID_AVD_HOME="$(mktemp -d "$lab/commvm.XXXXXX")"
cd "$ANDROID_AVD_HOME"
"$lab/rust/bin/rustc" --edition=2021 "$src/profile.rs" -o profile
./profile prepare
device() { "$adb" -P 5059 -s emulator-5588 "$@"; }
check_idle
"$adb" -P 5059 start-server
trap '"$adb" -P 5059 kill-server' EXIT
check_idle
gpu=${COMMVM_GPU:-host}
case "$gpu" in host|swiftshader_indirect) ;; *) exit 1 ;; esac
ram=${COMMVM_RAM:-1536}
case "$ram" in 1536|2048|2560) ;; *) echo "unsupported RAM"; exit 1 ;; esac
mem=(-memory "$ram")
gfx=()
case "${COMMVM_NO_VULKAN:-0}" in
 0) ;;
 1) gfx=(-feature -Vulkan) ;;
 *) exit 1 ;;
esac
case "${COMMVM_LOWRAM:-0}" in
 0) ;;
 1) mem+=(-lowram) ;;
 *) exit 1 ;;
esac
if [[ ${COMMVM_PERIOD5:-0} == 1 ]]; then
 [[ ${COMMVM_APP:-0} == 0 ]] || exit 1
 partition=${COMMVM_PARTITION:-vendor}
 case "$partition" in vendor|system) ;; *) exit 1 ;; esac
 python3 "$src/period_image.py" "$ANDROID_HOME/system-images/android-35/google_apis/arm64-v8a/$partition.img" "$PWD/period5.img"
 if [[ $partition == system ]]; then cp -c -n "$ANDROID_HOME/system-images/android-35/google_apis/arm64-v8a/encryptionkey.img" "$PWD/encryptionkey.img"; fi
 mem+=("-$partition" "$PWD/period5.img")
fi
if [[ -n ${COMMVM_HAL_DIR:-} ]]; then
 [[ ${COMMVM_VERIFY_HAL:-0} == 1 && ${COMMVM_PERIOD5:-0} == 0 && "$COMMVM_HAL_DIR" == "$lab"/hal-stage.*/images ]] || exit 1
 base="$ANDROID_HOME/system-images/android-35/google_apis/arm64-v8a"
 images="$PWD/isolated-sdk"
 mkdir "$images"
 for f in "$base"/*; do
   case "${f##*/}" in system.img|vendor.img) f="$COMMVM_HAL_DIR/${f##*/}" ;; esac
   cp -cR "$f" "$images/"
 done
 sed -i '' "s|^image.sysdir.1 = .*|image.sysdir.1 = $images/|" CommVM.avd/config.ini
 if [[ ${COMMVM_UNIT_PERIOD:-0} == 1 ]]; then
   python3 "$src/unit_period.py" "$images"
 fi
 mem+=(-verbose -show-kernel -sysdir "$images")
fi
if [[ ${COMMVM_QUALITY:-0} == 1 ]]; then
 [[ ${COMMVM_APP:-0} == 0 ]] || exit 1
 ! lsof -nPiTCP:8568 -sTCP:LISTEN >/dev/null || exit 1
 git -C "$src/../.." archive 6dc4371 tools/voice_lab/{check,clip_check}.py | tar xf -
 export LAB="$lab" LAB_TLS="$PWD"
 printf '[req]\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\n[ext]\nsubjectAltName=IP:127.0.0.1\nbasicConstraints=critical,CA:TRUE\n' > ssl.cnf
 openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=localhost -config ssl.cnf -keyout key -out cert 2>ssl.log
 mem+=(-grpc 8568 -grpc-tls-key "$PWD/key" -grpc-tls-cer "$PWD/cert" -grpc-tls-ca "$PWD/cert")
fi
nice -n 10 "$ANDROID_HOME/emulator/emulator" -avd CommVM -port 5588 -no-window -no-snapshot -no-audio -no-boot-anim -no-sim -gpu "$gpu" ${gfx[@]+"${gfx[@]}"} -cores "$cores" "${mem[@]}" >boot.log 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" || true; "$adb" -P 5059 kill-server' EXIT
until [[ $(device shell getprop sys.boot_completed 2>/dev/null | tr -d '\r') == 1 ]]; do
 if ! kill -0 "$pid" || ((SECONDS>120)); then tail -8 boot.log; exit 1; fi
 sleep 2
done
[[ $(device emu avd name |sed -n '1p'|tr -d '\r') == CommVM ]]
echo "ready at ${SECONDS}s gpu=$gpu"
grep '^hw.ramSize' CommVM.avd/hardware-qemu.ini
grep -E 'Increasing RAM|lower bound' boot.log || true
device shell 'svc wifi disable; svc data disable; getprop ro.config.low_ram; wm size; wm density; cat /sys/devices/system/cpu/online; grep -E "MemTotal|MemAvailable" /proc/meminfo'
if [[ ${COMMVM_PERIOD5:-0} == 1 ]]; then
 grep 'Partition.initPath.*period5.img' CommVM.avd/hardware-qemu.ini
 device shell 'grep " /vendor " /proc/mounts; getprop ro.hardware.audio.tinyalsa.period_count; lshal 2>/dev/null | grep -m2 audio@7' || true
fi
if [[ -n ${COMMVM_HAL_DIR:-} ]]; then
 opened=$(lsof -nP -p "$pid" -Fn)
 for disk in system vendor; do
   grep -Fx "n$images/$disk.img" <<<"$opened" || { echo "Unexpected $disk disk"; exit 1; }
 done
 grep -Ei 'verity.*(correct|corrupt|error)|fec.*correct' boot.log | tail -4 || true
 device shell getprop ro.hardware.audio
 device shell 'ps -A | grep -i audio' || true
 device logcat -d | grep -Ei 'impl.ranchu|audio.*(dlopen|cannot link|load.*module)|verity.*(error|corrupt)|CommVMInput' | tail -15 || true
 device shell sha256sum /vendor/lib64/hw/android.hardware.audio@7.1-impl.ranchu.so || echo "Guest digest unavailable"
fi
audio_probe() {
device push "$lab/minbuf35.jar" /data/local/tmp/minbuf.jar
device shell 'chmod 444 /data/local/tmp/minbuf.jar; CLASSPATH=/data/local/tmp/minbuf.jar app_process /system/bin MinBuffer'
device install -g "$lab/apk28/route.apk"
local since
if [[ ${COMMVM_VERIFY_HAL:-0} == 1 ]]; then
 since=$(device shell date +%s.%3N | tr -d '\r')
 [[ $since =~ ^[0-9]+[.][0-9]{3}$ ]] || return 1
fi
device shell am start -W -n local.routeprobe/.RouteProbe --ei size 320 | grep Status
sleep 1
local active
active=$(device shell dumpsys media.audio_flinger | awk '/^Input thread/{p=1} p && /HAL frame count|Sample rate:|Standby:/{print} /FrmCnt FrmRdy Sil/{p=0}')
echo "$active"
sleep 3
if [[ ${COMMVM_VERIFY_HAL:-0} == 1 ]]; then
 device logcat -d -T "$since" -s RouteProbe:I | grep readSize
 { echo "$active"; device logcat -d -T "$since" | grep -F 'CommVMInputV1 rate=' | tee /dev/stderr; } | python3 "$src/check_runtime.py"
else
 device logcat -d -s RouteProbe:I | grep readSize
fi
}
if [[ ${COMMVM_APP:-0} == 1 ]]; then
 source "$src/offline_app.sh"
else
 audio_probe
fi
if [[ ${COMMVM_QUALITY:-0} == 1 ]]; then
 "$lab/../venv/bin/python" -Bu "$src/quality_trial.py"
 exit 0
fi
if [[ ${COMMVM_PERIOD5:-0} == 1 || -n ${COMMVM_HAL_DIR:-} ]]; then exit 0; fi
sleep 10
if [[ -n ${COMMVM_SAMPLES:-} ]]; then
 python3 -B "$src/resource_probe.py" --samples "$COMMVM_SAMPLES" --pid "$pid"
fi
echo "RSS_KiB CPU_pct"
for i in 1 2 3 4 5; do
 ps -p "$pid" -o rss=,%cpu=
 sleep 1
done
sleep 20
echo "settled RSS_KiB CPU_pct"
for i in 1 2 3 4 5; do
 ps -p "$pid" -o rss=,%cpu=
 sleep 1
done
vmmap -summary "$pid" 2>/dev/null | grep 'Physical footprint:' || echo "physical footprint unavailable"
device shell 'grep -E "MemAvailable|SwapFree" /proc/meminfo'
if [[ ${COMMVM_APP:-0} == 1 ]]; then app_sample; fi
if [[ ${COMMVM_APP:-0} == 1 && ${COMMVM_POST_AUDIO:-0} == 1 ]]; then
 offline
 audio_probe
fi
