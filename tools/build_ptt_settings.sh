#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
app="CommAgent.app"
signing_identity=${PTT_SIGN_IDENTITY:-}
local_identity=""
if [ -z "$signing_identity" ] && [ -f .ptt-runtime/signing-identity ]; then
    local_identity=$(cat .ptt-runtime/signing-identity)
    if ! printf '%s\n' "$local_identity" | grep -Eq '^[0-9A-Fa-f]{40}$'; then
        printf '%s\n' 'Invalid PTT local signing fingerprint.' >&2
        exit 1
    fi
    signing_identity=$local_identity
fi

# Keep a certificate-signed installation from accidentally reverting to a local signature.
if [ -z "$signing_identity" ] && [ -d "$app" ] &&
    codesign -dv --verbose=2 "$app" 2>&1 | grep -q '^Authority='; then
    printf '%s\n' 'Configure the same signing identity before replacing the installed App.' >&2
    exit 1
fi

sign_code() {
    identifier=$1
    target=$2
    if [ -n "$local_identity" ]; then
        codesign --force --sign "$local_identity" --identifier "$identifier" --timestamp=none \
            --requirements "=designated => identifier \"$identifier\" and certificate leaf = H\"$local_identity\"" \
            "$target"
    else
        codesign --force --sign "${signing_identity:--}" --identifier "$identifier" "$target"
    fi
}

build=$(mktemp -d "./.ptt-settings-build.XXXXXX")
trap 'rm -rf "$build"' EXIT
mkdir -p "$build/Contents/MacOS" "$build/Contents/Resources"
if [ -f tools/CommAgent.icns ]; then
    cp tools/CommAgent.icns "$build/Contents/Resources/CommAgent.icns"
fi
cat > "$build/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>local.ptt.test-settings</string>
    <key>CFBundleName</key><string>CommAgent</string>
    <key>CFBundleDisplayName</key><string>CommAgent</string>
    <key>CFBundleIconFile</key><string>CommAgent</string>
    <key>CFBundleExecutable</key><string>PTTSettings</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <key>NSAudioCaptureUsageDescription</key><string>从 BlackHole 2ch 读取对讲机测试音频。</string>
    <key>NSMicrophoneUsageDescription</key><string>读取 BlackHole 2ch 虚拟输入以测试本地语音转写。</string>
</dict>
</plist>
PLIST
sdk_flags=""
if [ -d "/Library/Developer/CommandLineTools/SDKs/MacOSX26.sdk" ]; then
    sdk_flags="-sdk /Library/Developer/CommandLineTools/SDKs/MacOSX26.sdk"
fi
# shellcheck disable=SC2086
xcrun swiftc $sdk_flags -target "$(uname -m)-apple-macosx13.0" -swift-version 5 -parse-as-library -module-cache-path "$build/cache" \
    tools/CommVMReplyPlan.swift tools/CommVMCodexReply.swift tools/CommVMManualDot.swift tools/PTTSettings.swift -o "$build/Contents/MacOS/PTTSettings"
mkdir -p "$build/Contents/Helpers"
# shellcheck disable=SC2086
xcrun swiftc $sdk_flags -target "$(uname -m)-apple-macosx13.0" -swift-version 5 -module-cache-path "$build/cache" \
    tools/doubao_hotkey.swift -o "$build/Contents/Helpers/doubao_hotkey"
sign_code local.ptt.test-settings.doubao-hotkey "$build/Contents/Helpers/doubao_hotkey"
for helper in capture_ptt_input play_doubao_feed; do
    source=$helper
    if [ "$helper" = capture_ptt_input ]; then source=capture_blackhole; fi
    # shellcheck disable=SC2086
    xcrun swiftc $sdk_flags -target "$(uname -m)-apple-macosx13.0" -swift-version 5 -module-cache-path "$build/cache" \
        "tools/$source.swift" -o "$build/Contents/Helpers/$helper"
    sign_code "local.ptt.test-settings.$helper" "$build/Contents/Helpers/$helper"
done
rm -rf "$build/cache"
sign_code local.ptt.test-settings "$build"
codesign --verify --deep --strict "$build"
mkdir -p "$app"
cp -R "$build/Contents" "$app/"
printf '%s\n' "$PWD/$app"
