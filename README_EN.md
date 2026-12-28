<p align="center">
  <img src="assets/CommAgent-banner.jpg" alt="CommAgent — Command Multiple AI Agents with a Walkie-Talkie" width="100%" />
</p>

# CommAgent

> **Command multiple macOS AI coding agents (Codex, Antigravity, and any custom desktop Agent) in real time using a physical walkie-talkie.**

[中文文档](README.md) | **English**

CommAgent is a macOS (Apple Silicon) real-time voice relay and multi-agent command hub. Hold the PTT button on a physical walkie-talkie to dictate live, character-by-character directly into your target AI agent's native input box; say **"完毕" / "Over"** (customizable) to automatically strip the trigger phrase and press Enter. Switch channels on your radio and CommAgent automatically follows the group and routes your voice to the matching desktop agent — with **zero speaker playback** and **zero interference with Mac or remote desktop audio**.

> **Zero-Friction Install with Your AI Agent (Recommended):** Paste this prompt into **Antigravity / Codex / Claude Code / Cursor** and let your AI Agent install CommAgent for you:
>
> ```text
> Clone https://github.com/robinchen501/CommAgent and follow AGENT-INSTALL.md step by step to set up, build, sign, and verify CommAgent on my Mac. Pause and prompt me whenever a manual step is needed (such as macOS Accessibility permission, installing Telemic/Doubao, or signing in to Xiaomi Intercom).
> ```

---

## Key Features

- **Live Character-by-Character Dictation**: Captures raw PCM directly from a silent Android 35 emulator (`-no-audio` + `scrcpy 3.3.4`) → input-only virtual mic **Telemic** → **Doubao IME hands-free dictation**. Text appears live before you even release the PTT key.
- **Complete Audio Isolation**: The emulator runs with `-no-audio`, keeping your Mac speakers, headphones, system alerts, and remote desktop audio (e.g., UU Remote) 100% isolated from walkie-talkie traffic.
- **One Channel per Agent · Auto Group Following**:
  - Automatically routes dictation to the matching desktop app by group name keyword (e.g., `codex` → Codex, `Antigravity` → Antigravity).
  - Monitors intercom group speech events in real time: speaking in another group automatically switches the channel, replays the first clip so nothing is lost, and switches the active desktop target without overwriting each agent's draft.
- **Zero-Code Custom Agents**: Click **"管理目标…" (Manage Targets)** inside CommAgent to pick any running desktop app (or Chrome PWA installed as an app), bind a group keyword, and save to `.ptt-runtime/targets.json`.
- **120-Second Long Dictation & Voice Commands**: Supports continuous speech up to 120s (4s pause tolerance + instant stop on PTT release) plus built-in voice edit commands and optional blind-operation feedback sounds (`Tink` / `Pop` / `Basso`).
- **Integrated Emulator Lifecycle**: Launch the Android 35 emulator, open Xiaomi Intercom directly into the target group (via live XML UI matching, zero hardcoded coordinates), and shut down the emulator right from CommAgent.

---

## Architecture

```text
Physical Walkie-Talkie / Mobile PTT
        │  Network Intercom Group Audio
        ▼
Android 35 Emulator (-no-audio, port 5566, ADB 5039)
  ├─ Xiaomi Intercom (USAGE_MEDIA audio + logcat group events)
  └─ scrcpy 3.3.4 raw PCM stream (48 kHz)
        │
        ▼
tools/ptt_android_live.py (gain/limiter + 1.2× catch-up + PTT release detection)
        │  UDP 127.0.0.1:47811
        ▼
Telemic (Input-Only Virtual Mic) ──▶ Doubao IME Hands-Free (hotkey set to Left Option + Right Shift)
        │
        ▼
CommAgent.app (SwiftUI + macOS Accessibility)
  ├─ Brings target Agent to front & locates native/Electron composer
  ├─ Streams live text & executes voice edit commands
  └─ Strips end phrase & presses Enter to send
```

---

## Requirements

- **OS**: macOS 13+ (Apple Silicon recommended)
- **Dev Tools**: Xcode Command Line Tools (`xcode-select --install`), Python 3.10+
- **Dependencies**:
  1. **[Telemic](https://github.com/Telemic/Telemic)** (`0.8.0` signed driver recommended — dedicated input-only virtual mic for Doubao)
  2. **Doubao IME for macOS** (Settings → Voice Input: set Microphone to **`Telemic`**, and manually set the Hands-Free dictation shortcut to **`Left Option + Right Shift`** to match what `CommAgent.app` sends; to use a different key combo, edit `pressHandsFreeShortcut()` in `tools/PTTSettings.swift`)
  3. **Android 35 ARM64 Emulator** (AVD `PTTRealtime` with Google APIs Android 35 ARM64 image; install and sign in to Xiaomi Intercom inside the emulator)
  4. **Target AI Desktop Apps**: Codex (`ChatGPT.app`), Antigravity, or any custom macOS app

---

## Quick Start

### 1. Clone & Initialize Local Runtime

```sh
git clone https://github.com/robinchen501/CommAgent.git
cd CommAgent

# Create .ptt-runtime/venv, install Python deps, fetch & verify scrcpy-server v3.3.4
./tools/setup.sh
```

> Local runtime files (`.ptt-runtime/`), built `CommAgent.app`, and transcripts are git-ignored by default.

### 2. Install Prerequisites & Android 35 Emulator

1. **Install Telemic (Input-Only Virtual Mic)**
   - Download and install the signed `0.8.0` `.pkg` from [Telemic Releases](https://github.com/Telemic/Telemic/releases).
   - If `Telemic` does not appear immediately in macOS audio inputs, reboot or run:
     ```sh
     sudo killall coreaudiod
     ```
2. **Configure Doubao IME**
   - Install **Doubao IME for macOS** and switch your macOS input source to Doubao.
   - In **Doubao Settings → Voice Input**, set Microphone to **`Telemic`** and manually configure the hands-free dictation shortcut to **`Left Option + Right Shift`** (to match `CommAgent.app`'s simulated hotkey).
3. **Create the Android 35 ARM64 Emulator (`PTTRealtime`) & Install Xiaomi Intercom**
   - Install [Android Studio](https://developer.android.com/studio) (default SDK path `~/Library/Android/sdk` is auto-detected by CommAgent alongside `.ptt-runtime/avd-lab/sdk`) and check **Android SDK Command-line Tools** in *SDK Manager → SDK Tools*.
   - Run the one-line AVD installer (downloads `platform-tools`, `emulator`, Android 35 ARM64 image and creates `PTTRealtime`):
     ```sh
     ./tools/setup.sh --install-avd
     ```
   - Launch `emulator-5566` (ADB port `5039`) from `CommAgent.app` (**Launch Emulator**), then install your Xiaomi Intercom ARM64 APK, sign in, and create target groups (e.g., `codex`, `Antigravity`):
     ```sh
     ANDROID_ADB_SERVER_PORT=5039 ~/Library/Android/sdk/platform-tools/adb -s emulator-5566 install /path/to/xiaomi-intercom.apk
     ```

### 3. Build & Sign `CommAgent.app`

```sh
./tools/build_ptt_settings.sh
```

- Without a local certificate, the script uses ad-hoc signing. To preserve macOS Accessibility permissions across rebuilds, create a self-signed code-signing certificate in Keychain Access and save its 40-char SHA-1 fingerprint to `.ptt-runtime/signing-identity`.
- If you downloaded a prebuilt `CommAgent.app` from GitHub Releases and encounter macOS Gatekeeper, run once:
  ```sh
  xattr -cr CommAgent.app
  ```

### 4. Permissions & Launch

1. Open **System Settings → Privacy & Security → Accessibility** and enable **`CommAgent`**.
2. Open **`CommAgent.app`**, enable **Android 35 Live Audio**, click **Launch Emulator / Open Intercom**, then click **Start** (`启动`).
3. Once logs show `READY`, hold your walkie-talkie PTT key to speak, and say your end phrase (`完毕`) to send.

---

## Roadmap

- [ ] Optional direct macOS microphone / Bluetooth headset PTT mode (for users without a physical walkie-talkie)
- [ ] Pluggable `TargetAdapter` presets for popular IDE & AI desktop apps (Cursor, Claude Desktop, Windsurf, etc.)
- [ ] English UI localization inside `CommAgent.app`

---

## Documentation

- [AI Agent Automated Install Runbook](AGENT-INSTALL.md)
- [Chinese README](README.md)
- [Detailed macOS Usage Guide (ZH)](USAGE-MAC.md)
- [Engineering Lessons Learned (ZH)](LESSONS-LEARNED.md)
- [Maintenance & Architecture Handoff (ZH)](HANDOFF-PTT-CODEX-MAC.md)

---

## Disclaimer

CommAgent is an independent open-source project and is not affiliated with or endorsed by Xiaomi/Fengyu, ByteDance/Doubao, OpenAI, Google, or any other third-party vendor. This repository contains no third-party proprietary binaries, APKs, or OS images; users must obtain external applications legally from official sources and comply with their respective terms of service and macOS privacy policies.

---

## License

[MIT](LICENSE)
