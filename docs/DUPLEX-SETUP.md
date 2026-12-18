# CommVM 双向语音从零复现指南

本指南说明如何在 macOS（Apple Silicon）上基于 **Google 官方原版 Android 35 ARM64 模拟器**与本仓库公开的源码补丁，从零搭建完整的 CommAgent 双向语音回传环境。

> **安全边界**：本仓库不分发任何预编译系统镜像、APK 或密钥。所有运行期证书、探针、音频和 API Key 均仅保存在 `.gitignore` 忽略的 `.ptt-runtime/` 本机目录中。

---

## 整体架构

双向语音在单向听写基础上增加了回传通道：

```text
Agent 回复（Codex / Dot / Antigravity / Muse）
        │
        ▼
tools/commvm/live_reply.py（按句流水线分段 + 火山 TTS 2.0 / 本地 Tingting）
        │  gRPC + 127.0.0.1 双向 mTLS (端口 8568)
        ▼
Android 35 模拟器（CommVM，无头 4 核，ADB 5059，端口 5588，-no-audio）
  ├─ 开源音频 HAL（CommVMInputV1：8 kHz / 20 ms 周期对齐，零断流）
  └─ 小米对讲机（虚拟触控按麦 + 注入 PCM → 实体对讲机清晰收听）
```

---

## 步骤 1：安装 Python gRPC 依赖

在项目根目录的虚拟环境中补充安装 `grpcio` 和 `grpcio-tools`：

```sh
.ptt-runtime/venv/bin/pip install grpcio grpcio-tools
```

---

## 步骤 2：编译开源音频 HAL 模块（Linux x86_64）

Google 原版 Android 35 模拟器的默认音频 HAL 在 8 kHz 录音时会触发周期对齐问题，导致对讲机回传出现杂音或断流。本仓库在 [tools/commvm/verify_hal.py](../tools/commvm/verify_hal.py) 中公开了精确的 3 文件补丁（仅修改 `device/generic/goldfish/audio` 下的 `primary_device.cpp`、`talsa.cpp`、`util.cpp`）。

在一台已拉取官方 AOSP Android 15 源码并完成 `source build/envsetup.sh && lunch <arm64_emulator_product>` 的 Linux x86_64 主机上执行：

```sh
bash tools/commvm/build_hal.sh
```

脚本会自动：
1. 校验上游 3 个源码文件的原始哈希；
2. 临时打上补丁并编译 `android.hardware.audio@7.1-impl.ranchu.so`（AArch64）；
3. 校验产物内含 `CommVMInputV1 rate=` 标记并打印 SHA-256，退出时自动还原源码树。

取回编好的 `android.hardware.audio@7.1-impl.ranchu.so` 后，用仓库内的 [tools/commvm/stage_hal.py](../tools/commvm/stage_hal.py) / [tools/commvm/pack_hal.sh](../tools/commvm/pack_hal.sh) 替换到本机官方 Android 35 镜像副本的 `vendor` 分区中（放在 `.ptt-runtime/voice-lab/tx-profile/images/`）。

---

## 步骤 3：一键生成本机 gRPC 桩、mTLS 证书、参考音与探针

回到 macOS 项目根目录，运行：

```sh
bash tools/commvm/setup_duplex.sh
```

该脚本会自动在 `.ptt-runtime/` 内完成 4 件事（全部仅留本机，不进入 Git）：
1. 从官方 Android Emulator SDK 自带的 `emulator_controller.proto` 生成 `.ptt-runtime/grpc_gen/emulator_controller_pb2*.py`；
2. 用 `openssl` 生成仅绑定 `127.0.0.1` 的自签双向 mTLS 证书（`cert` + `key`，`0600` 权限）；
3. 调用 [tools/commvm/gen_reference_pcm.py](../tools/commvm/gen_reference_pcm.py) 生成 8 kHz 参考音 `test-minus3.pcm` 及 `reference.sha256`；
4. 若本机安装了 Android NDK（`ANDROID_NDK_HOME` 或 `~/Library/Android/sdk/ndk`），自动编译 [tools/commvm/local_probe.c](../tools/commvm/local_probe.c) 生成 Android 35 ARM64 录音自检探针 `commvm-local-probe-0849` 并记录 `probe.sha256`。

---

## 步骤 4：启动无头 4 核 CommVM 模拟器并推送探针

建议使用 `-no-window -cores 4 -memory 2048 -no-audio` 无头模式（避免 macOS GUI 渲染线程抢占导致 20 ms ALSA 周期抖动）：

```sh
PROFILE="$PWD/.ptt-runtime/voice-lab/tx-profile"
SDK="$PWD/.ptt-runtime/avd-lab/sdk"   # 或指向你的 ANDROID_SDK_ROOT

env ANDROID_ADB_SERVER_PORT=5059 \
  "$SDK/emulator/emulator" \
  -avd CommVM -port 5588 \
  -sysdir "$PROFILE/images" \
  -no-window -no-snapshot -no-audio -no-boot-anim -no-sim -no-metrics \
  -gpu host -cores 4 -memory 2048 \
  -grpc 8568 \
  -grpc-tls-key "$PROFILE/key" \
  -grpc-tls-cer "$PROFILE/cert" \
  -grpc-tls-ca "$PROFILE/cert"
```

模拟器启动完成后，将步骤 3 编译出的自检探针推入模拟器：

```sh
adb -P 5059 -s emulator-5588 push .ptt-runtime/voice-lab/commvm-local-probe-0849 /data/local/tmp/commvm-local-probe-0849
adb -P 5059 -s emulator-5588 shell chmod 755 /data/local/tmp/commvm-local-probe-0849
```

最后确保存在 `.ptt-runtime/avd-lab/use-live` 标记文件，并在模拟器内登录小米对讲机、进入目标群页面（`TalkActivity`）。

---

## 步骤 5：配置 CommAgent 双向语音

1. 重新构建并签名 App：`bash tools/build_ptt_settings.sh`，打开 `CommAgent.app`；
2. 打开 **「双向语音」** 页面：
   - 开启总开关，按需选择音色（本地离线 `Tingting`，或粘贴火山引擎 TTS 2.0 `X-Api-Key`，Key 仅保存为本机 `0600` 文件）；
   - 按群名勾选需要回传的客户端（Codex / Antigravity / Muse），推荐选择「按语音口令触发（Vibe Coding）」或为 Dot 勾选「Dot 模式」；
   - 点击 **「保存设置」**；
3. 打开 **「语音快捷指令」** 页面，可配置全局默认触发词以及 Dot / Muse / 普通聊天各自的专属触发词；
4. 点击 **「启动」**，日志显示 `CommVM 已绑定 · 双向 TLS 已连接` 与 `READY` 即可双向对讲。
