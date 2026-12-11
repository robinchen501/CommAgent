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
for arg in "$@"; do
    case "$arg" in
        --check) CHECK_ONLY=1 ;;
        --with-local-stt) WITH_LOCAL_STT=1 ;;
        -h|--help)
            cat <<'EOF'
Usage: ./tools/setup.sh [--check] [--with-local-stt]

  --check           仅检查本地环境状态，不下载或安装依赖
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

# 4. Telemic driver
if [ -d "/Library/Audio/Plug-Ins/HAL/Telemic.driver" ] \
    || system_profiler SPAudioDataType 2>/dev/null | grep -qi "Telemic"; then
    ok "Telemic 虚拟麦克风驱动已安装"
else
    warn "未检测到 Telemic 虚拟麦克风（请安装 Telemic 0.8.0: https://github.com/Telemic/Telemic）"
fi

# 5. Android 35 Emulator Lab
LAB_EMU="$RUNTIME/avd-lab/sdk/emulator/emulator"
LAB_AVD="$RUNTIME/avd-lab/avd/PTTRealtime.ini"
if [ -x "$LAB_EMU" ] && [ -f "$LAB_AVD" ]; then
    ok "Android 35 实时模拟器 (AVD: PTTRealtime)"
else
    warn "未检测到 .ptt-runtime/avd-lab 下的 Android 35 AVD (PTTRealtime)，请参考 README 配置 Android 35 ARM64 模拟器并安装小米对讲机"
fi

# 6. Built App
if [ -d "$PWD/CommAgent.app" ]; then
    ok "已构建 CommAgent.app"
else
    info "下一步运行 ./tools/build_ptt_settings.sh 构建 CommAgent.app"
fi

printf '=== 完成 ===\n'
