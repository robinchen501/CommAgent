# CommVM 双向语音从零复现指南（免服务器 + AI Agent 友好）

本指南说明如何在 macOS（Apple Silicon）上基于 **Google 官方原版 Android 35 ARM64 镜像**，几分钟内搭建完整的 CommAgent 双向语音回传环境——**无需 Linux 服务器，无需拉取 AOSP 源码编译**。

> **安全边界**：本仓库不分发任何系统镜像、APK 或密钥。唯一提供的可选预编译附件是 **279 KB 的开源音频 HAL 模块**（`android.hardware.audio@7.1-impl.ranchu.so`，仅修改 `device/generic/goldfish/audio` 下 3 个源码文件以对齐 8 kHz 录音周期，已 strip 且零隐私/零密钥），对应 Release 标签 [`duplex-hal-v1`](https://github.com/robinchen501/CommAgent/releases/tag/duplex-hal-v1)。注重极致可审计性的用户也可按步骤 2B 自行从 AOSP 源码编译。

---

## 小白一键复刻（直接发给你的 AI Agent）

把下面整段话发给 **Antigravity / Codex / Claude Code / Cursor**，它就会按下方「AI Agent 执行协议」一步步帮你搭好：

```text
请帮我拉取 https://github.com/robinchen501/CommAgent 的 feat/duplex-voice 分支，严格按仓库内的 docs/DUPLEX-SETUP.md「AI Agent 执行协议」在我这台 Mac 上完成 CommAgent 双向语音环境的搭建、预编译音频 HAL 注入（校验 SHA-256）、mTLS 证书与探针准备、构建签名；每到需要我手动操作（如系统权限授权、安装 Telemic/豆包、登录小米对讲机、可选粘贴火山 TTS Key）时停下来提示我，我完成后继续。
```

---

## 整体架构

```text
Agent 回复（Codex / Dot / Antigravity / Muse）
        │
        ▼
tools/commvm/live_reply.py（按句流水线分段 + 火山 TTS 2.0 / 本地 Tingting）
        │  gRPC + 127.0.0.1 双向 mTLS (端口 8568)
        ▼
Android 35 模拟器（CommVM，无头 4 核，ADB 5059，端口 5588，-no-audio）
  ├─ 开源音频 HAL（CommVMInputV1：8 kHz / 20 ms 周期对齐）
  └─ 小米对讲机（虚拟触控按麦 + 注入 PCM → 实体对讲机收听）
```

---

## AI Agent 执行协议（严格按序执行）

> **Agent 约束**：
> - 所有运行期产物（证书、私钥、镜像副本、探针、API Key）仅写入 `.ptt-runtime/`，**绝不提交到 Git**。
> - 绝不在日志或回复中回显任何 `X-Api-Key` 或私钥内容。
> - 每一步执行完必须检查「验收标准」；若涉及系统授权、账号登录或购买，必须暂停并提示用户完成。

### 步骤 0：准备分支与基础单向环境
- 确认当前在 `feat/duplex-voice` 分支。
- 若尚未完成单向基础环境（Xcode CLT、Python venv、Telemic 0.8.0、豆包输入法、Android 35 ARM64 rev.9 官方镜像），先按仓库内 [AGENT-INSTALL.md](../AGENT-INSTALL.md) 完成基础安装。
- 补充安装 gRPC 依赖：
  ```sh
  .ptt-runtime/venv/bin/pip install grpcio grpcio-tools
  ```
- **验收标准**：`.ptt-runtime/venv/bin/python -c "import grpc, grpc_tools"` 退出码为 0。

### 步骤 1：获取并校验预编译音频 HAL 模块（推荐，免服务器）
从 GitHub Release [`duplex-hal-v1`](https://github.com/robinchen501/CommAgent/releases/tag/duplex-hal-v1) 下载 `android.hardware.audio@7.1-impl.ranchu.so` 与 `SHA256SUMS.txt` 到 `.ptt-runtime/voice-lab/hal-release/`：

```sh
mkdir -p .ptt-runtime/voice-lab/hal-release
curl -fL -o .ptt-runtime/voice-lab/hal-release/android.hardware.audio@7.1-impl.ranchu.so \
  https://github.com/robinchen501/CommAgent/releases/download/duplex-hal-v1/android.hardware.audio@7.1-impl.ranchu.so
curl -fL -o .ptt-runtime/voice-lab/hal-release/SHA256SUMS.txt \
  https://github.com/robinchen501/CommAgent/releases/download/duplex-hal-v1/SHA256SUMS.txt
(cd .ptt-runtime/voice-lab/hal-release && shasum -a 256 -c SHA256SUMS.txt)
```

预期 SHA-256：
```text
69cf5e277b392358af3d8d467057fe9bd1ed40e726f54bb2eb0be0a77ce76e10
```

- **验收标准**：`shasum -a 256 -c` 输出 `OK`。

> **步骤 1B（可选，自行从 AOSP 源码编译）**：如需自己复现编译，可在已 `envsetup && lunch` 的 Linux x86_64 Android 15 源码树中执行 `bash tools/commvm/build_hal.sh`，脚本会校验上游 `primary_device.cpp`、`talsa.cpp`、`util.cpp` 哈希并临时打补丁编译出同一模块。

### 步骤 2：在 macOS 上秒级注入到官方镜像副本
定位本机 Google 官方 Android 35 ARM64 rev. 9 镜像目录（通常为 `$ANDROID_SDK_ROOT/system-images/android-35/google_apis/arm64-v8a` 或 `.ptt-runtime/avd-lab/sdk/system-images/android-35/google_apis/arm64-v8a`），使用 [tools/commvm/stage_hal.py](../tools/commvm/stage_hal.py) 在 APFS 克隆副本中原位安全替换（不会改动官方原镜像）：

```sh
SDK_IMG="<你的官方 android-35/google_apis/arm64-v8a 目录>"
PROFILE="$PWD/.ptt-runtime/voice-lab/local-profile"
mkdir -p .ptt-runtime/voice-lab
ln -sfn local-profile .ptt-runtime/voice-lab/tx-profile

python3 tools/commvm/stage_hal.py \
  "$SDK_IMG" \
  .ptt-runtime/voice-lab/hal-release/android.hardware.audio@7.1-impl.ranchu.so \
  69cf5e277b392358af3d8d467057fe9bd1ed40e726f54bb2eb0be0a77ce76e10 \
  "$PROFILE/images"
```

若 `stage_hal.py` 报 `unsupported size difference` 或 ABI 错误，说明当前本机镜像不是配套的 **Android 35 ARM64 rev. 9**，必须停止并提示用户，切勿强制覆盖。

- **验收标准**：`$PROFILE/images/` 内生成 `vendor.img`、`system.img` 与 `encryptionkey.img`，且 `stage_hal.py` 退出码为 0。

### 步骤 3：一键生成本机 gRPC 桩、mTLS 证书、参考音与探针
```sh
bash tools/commvm/setup_duplex.sh
```

脚本会自动完成：
1. 从官方 SDK 自带的 `emulator_controller.proto` 生成 `.ptt-runtime/grpc_gen/emulator_controller_pb2*.py`；
2. 用 `openssl` 生成仅绑定 `127.0.0.1` 的自签双向 mTLS 证书（`cert` + `key`，`0600` 权限）；
3. 调用 [tools/commvm/gen_reference_pcm.py](../tools/commvm/gen_reference_pcm.py) 生成 8 kHz 参考音 `test-minus3.pcm` 及 `reference.sha256`；
4. 若本机装有 Android NDK（`ANDROID_NDK_HOME` 或 `~/Library/Android/sdk/ndk`），自动编译 [tools/commvm/local_probe.c](../tools/commvm/local_probe.c) 生成 `commvm-local-probe-0849` 并记录 `probe.sha256`。

- **验收标准**：确认存在 `.ptt-runtime/grpc_gen/emulator_controller_pb2.py`、`$PROFILE/cert`、`$PROFILE/key`、`.ptt-runtime/voice-lab/test-minus3.pcm`；若第 4 步提示缺少 NDK，提示用户安装 Android NDK 后重跑 `setup_duplex.sh`。

### 步骤 4：启动无头 4 核 CommVM 模拟器、精简瘦身并推送探针
建议使用 `-no-window -cores 4 -lowram -memory 1536 -no-audio` 无头低内存模式（避免 macOS GUI 渲染线程抢占导致 20 ms ALSA 周期抖动，同时避免模拟器自动上调至 2560 MB）：

```sh
PROFILE="$PWD/.ptt-runtime/voice-lab/tx-profile"
SDK="$PWD/.ptt-runtime/avd-lab/sdk"   # 或你的 ANDROID_SDK_ROOT
mkdir -p .ptt-runtime/avd-lab
touch .ptt-runtime/avd-lab/use-live

env ANDROID_ADB_SERVER_PORT=5059 \
  "$SDK/emulator/emulator" \
  -avd CommVM -port 5588 \
  -sysdir "$PROFILE/images" \
  -no-window -no-snapshot -no-audio -no-boot-anim -no-sim -no-metrics \
  -gpu host -cores 4 -lowram -memory 1536 \
  -grpc 8568 \
  -grpc-tls-key "$PROFILE/key" \
  -grpc-tls-cer "$PROFILE/cert" \
  -grpc-tls-ca "$PROFILE/cert"
```

（若尚未创建名为 `CommVM` 的 AVD，可用 `avdmanager` 或参考 [tools/commvm/smoke.sh](../tools/commvm/smoke.sh) 创建一个 1536 MiB、540×960、210 dpi 的独立 AVD。）

模拟器启动就绪后，安全禁用无用 Google 预装应用与系统动画（可逆，随时可用 `pm enable` 恢复），并推入录音自检探针：
```sh
bash tools/commvm/debloat_emulator.sh
adb -P 5059 -s emulator-5588 push .ptt-runtime/voice-lab/commvm-local-probe-0849 /data/local/tmp/commvm-local-probe-0849
adb -P 5059 -s emulator-5588 shell chmod 755 /data/local/tmp/commvm-local-probe-0849
```

- **停顿点（用户手动操作）**：提示用户在模拟器内安装并登录小米对讲机，进入目标群对讲页（`TalkActivity`）。

### 步骤 5：构建签名 CommAgent.app 并配置双向语音
1. 构建并严格校验签名：
   ```sh
   bash tools/build_ptt_settings.sh
   codesign --verify --deep --strict --verbose=2 CommAgent.app
   ```
2. 跑通只读测试确认环境完整：
   ```sh
   .ptt-runtime/venv/bin/python -B -m unittest discover -s tools/commvm
   ```
3. **停顿点（用户手动操作）**：打开 `CommAgent.app`：
   - 授予 macOS 辅助功能权限（如未授权）；
   - 打开 **「双向语音」** 页 → 开启总开关 → 选择音色（本地离线 `Tingting`，或自行粘贴火山引擎 TTS 2.0 `X-Api-Key`，仅保存在本机 `0600` 文件）→ 按群名勾选 `Codex` / `Antigravity` / `Muse` 并保存；
   - 打开 **「语音快捷指令」** 页，按需配置全局默认触发词及 Dot / Muse 专属触发词；
   - 点击 **「启动」**，确认日志出现 `CommVM 已绑定 · 双向 TLS 已连接` 与 `READY · Android 35 实时取音（emulator-5588 → Telemic）`。
