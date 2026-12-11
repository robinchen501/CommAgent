#!/bin/sh
set -eu

cd "$(dirname "$0")/.."
RUNTIME="$PWD/.ptt-runtime"
VENV="$RUNTIME/venv"
SCRCPY_VER="3.3.4"
SCRCPY_DIR="$RUNTIME/scrcpy"
SCRCPY_JAR="$SCRCPY_DIR/scrcpy-server-v$SCRCPY_VER"
SCRCPY_URL="https://github.com/Genymobile/scrcpy/releases/download/v$SCRCPY_VER/scrcpy-server-v$SCRCPY_VER"
SCRCPY_SHA256="8588238c9a5a00aa542906b6ec7e6d5541d9ffb9b5d0f6e1bc0e365e2303079e"

CHECK_ONLY=0
WITH_LOCAL_STT=0
INSTALL_AVD=0
for arg in "$@"; do
    case "$arg" in
        --check) CHECK_ONLY=1 ;;
        --with-local-stt) WITH_LOCAL_STT=1 ;;
        --install-avd) INSTALL_AVD=1 ;;
        -h|--help)
            cat <<'EOF'
Usage: ./tools/setup.sh [--check] [--install-avd] [--with-local-stt]

  --check           仅检查本地环境状态，不下载或安装依赖
  --install-avd     使用本机 Android SDK 自动拉取 Android 35 ARM64 镜像并创建 PTTRealtime AVD
  --with-local-stt  额外安装 faster-whisper（仅旧版离线本地转写模式需要）
EOF
            exit 0
            ;;
        *)
            printf 'Unknown option: %s\n' "$arg" >&2
            exit 2
            ;;
    esac
done

ok()   { printf '  [OK]   %s\n' "$1"; }
warn() { printf '  [WARN] %s\n' "$1"; }
info() { printf '  [INFO] %s\n' "$1"; }

resolve_android_sdk() {
    for cand in \
        "$RUNTIME/avd-lab/sdk" \
        "${ANDROID_HOME:-}" \
        "${ANDROID_SDK_ROOT:-}" \
        "$HOME/Library/Android/sdk"
    do
        [ -n "$cand" ] || continue
        if [ -d "$cand/platform-tools" ] || [ -d "$cand/emulator" ] || [ -d "$cand/cmdline-tools" ]; then
            printf '%s\n' "$cand"
            return 0
        fi
    done
    return 1
}

resolve_avd_ini() {
    for cand in \
        "$RUNTIME/avd-lab/avd/PTTRealtime.ini" \
        "${ANDROID_AVD_HOME:-}/PTTRealtime.ini" \
        "$HOME/.android/avd/PTTRealtime.ini"
    do
        if [ -f "$cand" ]; then
            printf '%s\n' "$cand"
            return 0
        fi
    done
    return 1
}

printf '=== CommAgent 环境检查与初始化 ===\n'

# 1. Xcode Command Line Tools
if command -v xcrun >/dev/null 2>&1 && xcrun --find swiftc >/dev/null 2>&1; then
    ok "Xcode Command Line Tools (swiftc)"
else
    warn "未检测到 swiftc，请先运行: xcode-select --install"
fi

# 2. Python 3 & venv
if ! command -v python3 >/dev/null 2>&1; then
    warn "未检测到 python3，请先安装 Python 3.10+"
    exit 1
fi

if [ -x "$VENV/bin/python" ]; then
    ok "Python 虚拟环境: .ptt-runtime/venv"
elif [ "$CHECK_ONLY" -eq 1 ]; then
    warn "尚未创建 .ptt-runtime/venv（运行 ./tools/setup.sh 可自动创建）"
else
    info "正在创建 .ptt-runtime/venv ..."
    mkdir -p "$RUNTIME"
    python3 -m venv "$VENV"
    "$VENV/bin/python" -m pip install --upgrade pip >/dev/null
    "$VENV/bin/python" -m pip install numpy opencc-python-reimplemented
    if [ "$WITH_LOCAL_STT" -eq 1 ]; then
        "$VENV/bin/python" -m pip install faster-whisper
    fi
    ok "Python 虚拟环境与依赖安装完成"
fi

if [ -x "$VENV/bin/python" ]; then
    if "$VENV/bin/python" -c "import numpy, opencc" >/dev/null 2>&1; then
        ok "Python 核心依赖 (numpy, opencc)"
    elif [ "$CHECK_ONLY" -eq 1 ]; then
        warn "Python 虚拟环境缺少 numpy 或 opencc-python-reimplemented"
    else
        info "正在补装 numpy 与 opencc-python-reimplemented ..."
        "$VENV/bin/python" -m pip install numpy opencc-python-reimplemented
        ok "Python 核心依赖已补装"
    fi
fi

# 3. scrcpy-server v3.3.4
if [ -f "$SCRCPY_JAR" ]; then
    actual_sha=$(shasum -a 256 "$SCRCPY_JAR" | awk '{print $1}')
    if [ "$actual_sha" = "$SCRCPY_SHA256" ]; then
        ok "scrcpy-server v$SCRCPY_VER (SHA-256 校验通过)"
    else
        warn "scrcpy-server 校验不匹配 ($actual_sha)，建议删除后重新运行 setup.sh"
    fi
elif [ "$CHECK_ONLY" -eq 1 ]; then
    warn "缺少 .ptt-runtime/scrcpy/scrcpy-server-v$SCRCPY_VER（运行 ./tools/setup.sh 可自动下载）"
else
    info "正在下载 scrcpy-server v$SCRCPY_VER ..."
    mkdir -p "$SCRCPY_DIR"
    curl -fsSL "$SCRCPY_URL" -o "$SCRCPY_JAR.tmp"
    actual_sha=$(shasum -a 256 "$SCRCPY_JAR.tmp" | awk '{print $1}')
    if [ "$actual_sha" != "$SCRCPY_SHA256" ]; then
        rm -f "$SCRCPY_JAR.tmp"
        printf 'SHA-256 mismatch for scrcpy-server: got %s\n' "$actual_sha" >&2
        exit 1
    fi
    mv "$SCRCPY_JAR.tmp" "$SCRCPY_JAR"
    ok "scrcpy-server v$SCRCPY_VER 已下载并通过 SHA-256 校验"
fi

# Enable Android 35 live audio mode by default on fresh setup
if [ "$CHECK_ONLY" -eq 0 ] && [ ! -f "$RUNTIME/avd-lab/use-live" ]; then
    mkdir -p "$RUNTIME/avd-lab"
    touch "$RUNTIME/avd-lab/use-live"
fi

# 4. Telemic driver
if [ -d "/Library/Audio/Plug-Ins/HAL/Telemic.driver" ] \
    || system_profiler SPAudioDataType 2>/dev/null | grep -qi "Telemic"; then
    ok "Telemic 虚拟麦克风驱动已安装"
else
    warn "未检测到 Telemic 虚拟麦克风（请下载安装 Telemic 0.8.0: https://github.com/Telemic/Telemic/releases ）"
fi

# 5. Android 35 SDK & PTTRealtime AVD
SDK_DIR=$(resolve_android_sdk || true)
AVD_INI=$(resolve_avd_ini || true)
if [ -n "$SDK_DIR" ] && [ -x "$SDK_DIR/emulator/emulator" ] && [ -n "$AVD_INI" ]; then
    ok "Android 35 实时模拟器已就绪 (SDK: $SDK_DIR, AVD: PTTRealtime)"
elif [ "$INSTALL_AVD" -eq 1 ]; then
    if [ -z "$SDK_DIR" ]; then
        warn "未找到 Android SDK。请先安装 Android Studio（会自动安装到 ~/Library/Android/sdk）并安装 Android SDK Command-line Tools，再重跑 ./tools/setup.sh --install-avd"
        exit 1
    fi
    SDKMGR="$SDK_DIR/cmdline-tools/latest/bin/sdkmanager"
    AVDMGR="$SDK_DIR/cmdline-tools/latest/bin/avdmanager"
    if [ ! -x "$SDKMGR" ] || [ ! -x "$AVDMGR" ]; then
        warn "在 $SDK_DIR 中未找到 cmdline-tools/latest（请在 Android Studio → SDK Manager → SDK Tools 勾选 Android SDK Command-line Tools）"
        exit 1
    fi
    info "正在安装 platform-tools、emulator 与 Android 35 ARM64 系统镜像..."
    yes | "$SDKMGR" --sdk_root="$SDK_DIR" --licenses >/dev/null 2>&1 || true
    "$SDKMGR" --sdk_root="$SDK_DIR" "platform-tools" "emulator" "system-images;android-35;google_apis;arm64-v8a"
    info "正在创建 AVD: PTTRealtime ..."
    printf 'no\n' | "$AVDMGR" create avd -n PTTRealtime -k "system-images;android-35;google_apis;arm64-v8a" --force
    ok "Android 35 AVD (PTTRealtime) 创建完成"
else
    warn "未检测到 Android 35 模拟器或 PTTRealtime AVD（安装 Android Studio 后运行 ./tools/setup.sh --install-avd 可一键创建）"
fi

# 6. Built App
if [ -d "$PWD/CommAgent.app" ]; then
    ok "已构建 CommAgent.app"
else
    info "下一步运行 ./tools/build_ptt_settings.sh 构建 CommAgent.app"
fi

printf '=== 完成 ===\n'
