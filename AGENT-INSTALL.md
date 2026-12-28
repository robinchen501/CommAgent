# CommAgent · AI Agent Automated Install Runbook

> **Audience**: AI Coding Agents (Antigravity, Codex, Claude Code, Cursor, Gemini CLI, etc.) installing **CommAgent** on a user's macOS machine.
>
> **Branch Note (`feat/commvm-lite`)**: If you are installing the **`feat/commvm-lite`** bidirectional voice edition (`emulator-5588`, ADB `5059`, gRPC `8568` mTLS, `launchd` Interactive hosting, Volcengine/local TTS), follow Phase 0–2 below for base macOS/Telemic/Doubao dependencies, then follow **[docs/COMMVM-LITE-SETUP.md](docs/COMMVM-LITE-SETUP.md)** for the complete CommVM Lite emulator, 10-year mTLS cert, `launchd`, TTS, and `CommAgent.app` setup.
>
> **Goal**: Take a fresh macOS (Apple Silicon) machine from `git clone` to a verified, working `CommAgent.app` with Android 35 silent audio capture (`emulator-5566` on `main`, or `emulator-5588` + bidirectional voice on `feat/commvm-lite`).

---

## Agent Operating Rules

1. **Follow phases in order** and run every verification command before advancing.
2. **Never ask for passwords or secrets**, never download unofficial/third-party APKs on the user's behalf, and never attempt to bypass macOS Accessibility / Privacy prompts.
3. **Stop cleanly at every `HUMAN CHECKPOINT`** and give the user short, concrete click-by-click instructions. Wait for the user to reply before continuing.
4. **Keep everything self-contained**: all Python virtualenvs, `scrcpy-server`, and runtime files live inside `.ptt-runtime/` (git-ignored). Do not modify system Python.
5. **Respect existing signing identities**: if `.ptt-runtime/signing-identity` already exists, never overwrite it.

---

## Phase 0 — Pre-flight Check

Run in the repository root:

```sh
sw_vers
uname -m
xcode-select -p || true
python3 --version
./tools/setup.sh --check || true
```

- **Requirement**: macOS 13+ (Apple Silicon `arm64` strongly recommended), Python 3.10+, and Xcode Command Line Tools (`swiftc`).
- If `xcode-select -p` fails, ask the user to run `xcode-select --install` in Terminal and finish the popup installer (**HUMAN CHECKPOINT**), then re-verify `xcrun --find swiftc`.

---

## Phase 1 — Initialize Python Runtime & `scrcpy-server`

Run:

```sh
./tools/setup.sh
```

Verify:
- `.ptt-runtime/venv/bin/python -c "import numpy, opencc"` exits `0`.
- `.ptt-runtime/scrcpy/scrcpy-server-v3.3.4` exists and passes SHA-256 verification.
- `.ptt-runtime/avd-lab/use-live` exists (enables Android 35 live audio mode by default).

---

## Phase 2 — Telemic Virtual Mic & Doubao IME

Check whether Telemic is installed:

```sh
ls -d /Library/Audio/Plug-Ins/HAL/Telemic.driver 2>/dev/null || system_profiler SPAudioDataType | grep -i Telemic || true
```

### HUMAN CHECKPOINT 1 (skip only if already installed & configured)
Ask the user to complete these steps and reply **"好了 / Done"**:
1. **Install Telemic `0.8.0`**: Download the signed `.pkg` from https://github.com/Telemic/Telemic/releases and install it.
   - If `Telemic` does not appear immediately after install, ask the user to reboot or run `sudo killall coreaudiod` in their own Terminal.
2. **Install & configure Doubao IME (macOS)**:
   - Switch macOS active input source to **豆包输入法**.
   - Open Doubao Settings → **语音输入**:
     - Set **麦克风 (Microphone)** explicitly to **`Telemic`**.
     - Enable **免按听写 (Hands-Free Dictation)** and **manually set its shortcut to `左 Option + 右 Shift`** (Doubao's default is different; `CommAgent.app` currently simulates `Left Option + Right Shift` in `pressHandsFreeShortcut()`).

After the user confirms, verify Telemic is detected before continuing.

---

## Phase 3 — Android 35 ARM64 Emulator (`PTTRealtime`)

Check whether an Android SDK and the `PTTRealtime` AVD already exist:

```sh
./tools/setup.sh --check
```

- If output shows `[OK] Android 35 实时模拟器已就绪`, skip to Phase 4.
- If Android SDK is detected (`.ptt-runtime/avd-lab/sdk`, `$ANDROID_HOME`, or `~/Library/Android/sdk`) with `cmdline-tools/latest`, run:
  ```sh
  ./tools/setup.sh --install-avd
  ```
- If no Android SDK or `cmdline-tools/latest` is found, pause for **HUMAN CHECKPOINT 2**:
  - Ask the user to install [Android Studio](https://developer.android.com/studio), open **SDK Manager → SDK Tools**, check **Android SDK Command-line Tools (latest)**, click Apply, and reply **"好了 / Done"**.
  - Once confirmed, re-run `./tools/setup.sh --install-avd` and verify `[OK] Android 35 实时模拟器已就绪`.

---

## Phase 4 — Build, Sign & Authorize `CommAgent.app`

Run:

```sh
./tools/build_ptt_settings.sh
codesign --verify --deep --strict --verbose=2 CommAgent.app
```

> **Tip for power users**: To prevent macOS from resetting Accessibility permission on future rebuilds, the user may create a self-signed Code Signing certificate in Keychain Access and save its 40-char SHA-1 fingerprint to `.ptt-runtime/signing-identity`.

Verify helper tools:

```sh
./CommAgent.app/Contents/Helpers/play_doubao_feed --probe-telemic
./CommAgent.app/Contents/Helpers/doubao_hotkey --sources
```

- `play_doubao_feed --probe-telemic` must exit `0` (confirms Telemic driver is live).
- `doubao_hotkey --sources` should show `Current input source: com.bytedance.inputmethod.doubaoime...`.

### HUMAN CHECKPOINT 3 — macOS Accessibility Permission
Ask the user to:
1. Open **System Settings → Privacy & Security → Accessibility (隐私与安全性 → 辅助功能)**.
2. Click `+`, add `CommAgent.app` from the repository root, and toggle it **ON**.
3. Double-click `CommAgent.app` to open it, then reply **"好了 / Done"**.

Verify permission:

```sh
./CommAgent.app/Contents/Helpers/doubao_hotkey --check
```

Must exit `0`.

---

## Phase 5 — Boot Emulator, Install Xiaomi Intercom & Sign In

1. Ask the user to click **「启动模拟器」** inside `CommAgent.app` (this launches `PTTRealtime` on port `5566` with `-no-audio` and ADB port `5039`).
2. Wait until `sys.boot_completed` returns `1`:
   ```sh
   ADB=$(command -v adb || echo "$HOME/Library/Android/sdk/platform-tools/adb")
   [ -x .ptt-runtime/avd-lab/sdk/platform-tools/adb ] && ADB=.ptt-runtime/avd-lab/sdk/platform-tools/adb
   "$ADB" -P 5039 -s emulator-5566 shell getprop sys.boot_completed
   ```
3. Check if Xiaomi Intercom (`com.ifengyu.intercom`) is installed:
   ```sh
   "$ADB" -P 5039 -s emulator-5566 shell pm list packages com.ifengyu.intercom
   ```
   - If empty, ask the user for the local path to their legally obtained Xiaomi Intercom ARM64 `.apk` (or ask them to drag it onto the emulator window), then run:
     ```sh
     "$ADB" -P 5039 -s emulator-5566 install "<path-to-apk>"
     ```
4. **HUMAN CHECKPOINT 4**: Ask the user to open **小米对讲机** inside the emulator, sign in to their account, and enter or create their target groups (e.g., `codex`, `Antigravity`).

---

## Phase 6 — Final End-to-End Verification

1. Verify group channel detection from the emulator:
   ```sh
   .ptt-runtime/venv/bin/python tools/ptt_group_channel.py
   ```
   Expected JSON output: `{"name": "<active-group-name>"}` (e.g. `{"name": "Antigravity"}`).
2. Guide the user for their first live test:
   - Open their target desktop AI Agent (e.g., Antigravity or Codex).
   - In `CommAgent.app`, confirm **「使用 Android 35 实时取音（无外放）」** is checked and **「当前通道」** displays their group name.
   - Click **「启动」** and wait for `READY` in the log view.
   - Hold the walkie-talkie PTT key and say **"测试测试"**, release, verify live text appears in the target app, then press again and say **"完毕"** to confirm auto-strip + Enter submission.
   - Remind them they can add any additional desktop AI Agent (Workbuddy, Qwen, Cursor, Chrome PWAs, etc.) via **「管理目标…」** with zero code changes.

---

## Troubleshooting Quick Reference

| Symptom | Likely Cause | Fix |
| --- | --- | --- |
| `未检测到纯输入 Telemic 设备` | Telemic driver not loaded yet | Install Telemic `0.8.0` `.pkg` and run `sudo killall coreaudiod` (or reboot) |
| `doubao_hotkey --check` fails | Accessibility permission not granted or stale after ad-hoc rebuild | Remove old entry in System Settings → Accessibility, re-add `CommAgent.app`, quit & reopen |
| `请先将系统输入法切换为豆包` | Active macOS keyboard is not Doubao | Switch macOS input source to Doubao IME |
| Emulator boots but no audio detected | `remote_submix` volume too low or Xiaomi Intercom not playing | `ptt_android_live.py` auto-raises `remote_submix` to ≥ 13/15; ensure Intercom is logged in & in a group |
| Gatekeeper blocks downloaded `.app` | macOS quarantine attribute | Run `xattr -cr CommAgent.app` once |
