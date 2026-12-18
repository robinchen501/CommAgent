#!/bin/bash
# Prepare local CommVM bidirectional-voice prerequisites under .ptt-runtime/
# (gRPC stubs, 127.0.0.1-only mTLS cert/key, reference PCM, and optional NDK probe build).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RT="$ROOT/.ptt-runtime"
LAB="$RT/voice-lab"
PROFILE="$LAB/tx-profile"
VENV_PY="$RT/venv/bin/python"
[[ -x "$VENV_PY" ]] || VENV_PY="python3"

mkdir -p "$LAB" "$RT/grpc_gen"

# 1. Generate Android Emulator gRPC Python stubs from official SDK proto.
PROTO=""
for cand in \
  "${ANDROID_SDK_ROOT:-}/emulator/lib/emulator_controller.proto" \
  "${ANDROID_HOME:-}/emulator/lib/emulator_controller.proto" \
  "$RT/avd-lab/sdk/emulator/lib/emulator_controller.proto" \
  "$LAB/api35/sdk/emulator/lib/emulator_controller.proto" \
  "$HOME/Library/Android/sdk/emulator/lib/emulator_controller.proto"; do
  if [[ -f "$cand" ]]; then
    PROTO="$cand"
    break
  fi
done

if [[ -n "$PROTO" ]]; then
  echo "[1/4] Generating gRPC stubs from $PROTO ..."
  "$VENV_PY" -m grpc_tools.protoc \
    -I "$(dirname "$PROTO")" \
    --python_out="$RT/grpc_gen" \
    --grpc_python_out="$RT/grpc_gen" \
    "$PROTO"
  echo "      OK: $RT/grpc_gen/emulator_controller_pb2.py"
else
  echo "[1/4] SKIP: emulator_controller.proto not found (set ANDROID_SDK_ROOT and install grpcio-tools)." >&2
fi

# 2. Generate local-only 127.0.0.1 self-signed mTLS cert/key if missing.
if [[ ! -e "$PROFILE" ]]; then
  mkdir -p "$LAB/local-profile"
  ln -sfn "local-profile" "$PROFILE"
fi
PROFILE_REAL="$(cd "$PROFILE" && pwd)"
if [[ ! -f "$PROFILE_REAL/cert" || ! -f "$PROFILE_REAL/key" ]]; then
  echo "[2/4] Generating 127.0.0.1-only mTLS certificate in $PROFILE_REAL ..."
  cat > "$PROFILE_REAL/ssl.cnf" <<'EOF'
[req]
distinguished_name = dn
x509_extensions = v3_ext
prompt = no
[dn]
CN = 127.0.0.1
[v3_ext]
subjectAltName = IP:127.0.0.1
extendedKeyUsage = serverAuth, clientAuth
EOF
  openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
    -keyout "$PROFILE_REAL/key" \
    -out "$PROFILE_REAL/cert" \
    -config "$PROFILE_REAL/ssl.cnf" >/dev/null 2>&1
  chmod 600 "$PROFILE_REAL/key" "$PROFILE_REAL/cert"
  echo "      OK: cert & key generated (0600, SAN=127.0.0.1)"
else
  echo "[2/4] OK: existing mTLS cert/key preserved in $PROFILE_REAL"
fi

# 3. Generate deterministic reference PCM if missing.
if [[ ! -f "$LAB/test-minus3.pcm" ]]; then
  echo "[3/4] Generating deterministic 8 kHz reference PCM ..."
  "$VENV_PY" "$ROOT/tools/commvm/gen_reference_pcm.py" "$LAB/test-minus3.pcm"
else
  echo "[3/4] OK: existing $LAB/test-minus3.pcm preserved"
fi

# 4. Compile Android 35 ARM64 local loopback probe if Android NDK is available.
NDK_CLANG=""
if [[ -n "${ANDROID_NDK_HOME:-}" ]]; then
  NDK_CLANG="$(find "$ANDROID_NDK_HOME/toolchains/llvm/prebuilt" -name 'aarch64-linux-android35-clang' 2>/dev/null | head -n 1 || true)"
fi
if [[ -z "$NDK_CLANG" ]]; then
  NDK_CLANG="$(find "$HOME/Library/Android/sdk/ndk" -name 'aarch64-linux-android35-clang' 2>/dev/null | sort -V | tail -n 1 || true)"
fi

if [[ -n "$NDK_CLANG" ]]; then
  echo "[4/4] Building Android 35 ARM64 local_probe with $NDK_CLANG ..."
  "$NDK_CLANG" -O2 -Wall -Wextra "$ROOT/tools/commvm/local_probe.c" -laaudio -o "$LAB/commvm-local-probe-0849"
  shasum -a 256 "$LAB/commvm-local-probe-0849" | awk '{print $1}' > "$LAB/probe.sha256"
  echo "      OK: $LAB/commvm-local-probe-0849 (sha256=$(cat "$LAB/probe.sha256"))"
  echo "      Push to emulator once booted:"
  echo "        adb -P 5059 -s emulator-5588 push \"$LAB/commvm-local-probe-0849\" /data/local/tmp/commvm-local-probe-0849"
  echo "        adb -P 5059 -s emulator-5588 shell chmod 755 /data/local/tmp/commvm-local-probe-0849"
else
  echo "[4/4] SKIP: Android NDK not found (set ANDROID_NDK_HOME to build tools/commvm/local_probe.c)." >&2
fi
