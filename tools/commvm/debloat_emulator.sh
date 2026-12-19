#!/bin/bash
# Safely disable unused Google bloatware and animations inside the CommVM/PTT Android 35 emulator.
# Reversible: re-enable any package with `adb shell pm enable <pkg>`.
# Preserves Xiaomi Intercom (com.ifengyu.intercom), GMS core, WebView, Launcher, Settings, and SystemUI.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ADB="${COMMAGENT_ADB:-$ROOT/.ptt-runtime/voice-lab/api35/sdk/platform-tools/adb}"
[[ -x "$ADB" ]] || ADB="${COMMAGENT_ADB:-$ROOT/.ptt-runtime/avd-lab/sdk/platform-tools/adb}"
[[ -x "$ADB" ]] || ADB="$(command -v adb)"
PORT="${COMMAGENT_ADB_PORT:-5059}"
SERIAL="${COMMAGENT_EMU_SERIAL:-emulator-5588}"

BLOAT_PACKAGES=(
  com.google.android.googlequicksearchbox
  com.google.android.apps.wellbeing
  com.google.android.tts
  com.google.android.apps.messaging
  com.android.chrome
  com.google.android.as
  com.google.android.as.oss
  com.google.android.apps.safetyhub
  com.google.android.settings.intelligence
  com.google.android.deskclock
  com.google.android.youtube
  com.google.android.apps.youtube.music
  com.google.android.apps.maps
  com.google.android.apps.photos
  com.google.android.apps.docs
  com.google.android.gm
  com.google.android.calendar
  com.google.android.contacts
  com.google.android.dialer
  com.google.android.apps.restore
  com.google.android.feedback
  com.google.android.printservice.recommendation
  com.android.printspooler
)

echo "Target: $SERIAL (ADB port $PORT)"
disabled=0
for pkg in "${BLOAT_PACKAGES[@]}"; do
  if "$ADB" -P "$PORT" -s "$SERIAL" shell pm path "$pkg" >/dev/null 2>&1; then
    "$ADB" -P "$PORT" -s "$SERIAL" shell pm disable-user --user 0 "$pkg" >/dev/null 2>&1 || true
    "$ADB" -P "$PORT" -s "$SERIAL" shell am force-stop "$pkg" >/dev/null 2>&1 || true
    echo "  disabled: $pkg"
    disabled=$((disabled + 1))
  fi
done

# Turn off UI animations to cut CPU/GPU overhead.
for key in window_animation_scale transition_animation_scale animator_duration_scale; do
  "$ADB" -P "$PORT" -s "$SERIAL" shell settings put global "$key" 0 >/dev/null 2>&1 || true
done

echo "Done: disabled $disabled packages and turned off animations."
