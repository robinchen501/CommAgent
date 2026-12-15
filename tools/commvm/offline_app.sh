# Sourced by smoke.sh after verifying the disposable AVD.
offline() {
  device shell dumpsys connectivity | grep -F 'Active default network: none' >/dev/null
}
app_sample() {
  offline
  local now
  now=$(device shell pidof com.ifengyu.intercom | tr -d '\r')
  [[ "$now" == "$app_pid" && -n "$now" ]]
  device shell dumpsys activity activities | grep 'topResumedActivity.*com.ifengyu.intercom/' | head -1
  device shell dumpsys meminfo "$app_pid" | grep 'TOTAL PSS:'
  device shell 'grep -E "MemAvailable|SwapFree" /proc/meminfo'
}
apk="$lab/../avd-lab/intercom.apk"
[[ $(shasum -a 256 "$apk" | awk '{print $1}') == eba795bea228ff5a5d68f228214a3e4af552649f9931506eaae42d49e6c8d6c6 ]]
device shell cmd connectivity airplane-mode enable
sleep 2
for attempt in {1..10}; do
  if offline; then break; fi
  sleep 1
done
offline || { echo "No confirmed offline state; aborting before install" >&2; exit 1; }
device install --no-incremental "$apk"
offline
device shell am start -W -n com.ifengyu.intercom/.ui.SplashActivity | grep -E 'Status:|TotalTime:'
sleep 3
app_pid=$(device shell pidof com.ifengyu.intercom | tr -d '\r')
app_sample
