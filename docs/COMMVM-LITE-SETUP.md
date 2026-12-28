# CommVM Lite 完整复现与部署指南（`feat/commvm-lite`）

本文档用于在一台全新的 Apple Silicon Mac 上，完整复现 **`feat/commvm-lite`** 分支的**精简无头 Android 35 模拟器 + 全双工双向语音回传 + 长期常驻**体验（实测 34 小时+ 零断流、发包 `>35ms 0 次`、首声 ~3.5 秒、后续连播 35–42 秒/段）。

> **一键交给 AI Agent 自动安装（推荐）**：把下面这段话直接发给你的 AI Agent（Antigravity / Codex / Claude Code / Cursor）：
>
> ```text
> 请帮我克隆 https://github.com/robinchen501/CommAgent 并切换到 feat/commvm-lite 分支，严格按照仓库内的 docs/COMMVM-LITE-SETUP.md（以及 AGENT-INSTALL.md 的基础依赖部分）在这台 Mac 上完成环境初始化、10 年期本机双向 TLS 证书生成、CommVM 模拟器（端口 5588 / ADB 5059 / gRPC 8568）配置、launchd 常驻部署、可选火山 TTS 配置以及 CommAgent.app 的编译签名；遇到需要我手动授权、登录小米对讲机或填入 API Key 的步骤时停下来提示我。
> ```

---

## 一、与 `main`（`v0.4.5`）的核心差异

| 维度 | `main` (`v0.4.5`) | `feat/commvm-lite`（本分支） |
|---|---|---|
| 通信方向 | 单向语音上屏（对讲机 → AI 输入框） | **全双工双向语音**（对讲机 → AI 输入框，AI 回复 → TTS → 对讲机） |
| 模拟器架构 | 常规窗口/无外放模拟器（`5566 / 5039`） | **无头低内存精简 CommVM**（`5588 / 5059 / gRPC 8568 mTLS`，`-lowram -memory 1536`） |
| 音频注入与音质 | 无回传发射 | gRPC `injectAudio` + 16-tap Blackman-sinc `+5568 ppm` 漂移补偿 + 可选定制 `fit.so` HAL 镜像 |
| 首声延迟与连播 | — | 长回复首段 ≤ 55 字优先合成（**~3.5 秒出第一声**），后续段后台并发合成并自动拼满至 **35–42 秒/段** |
| 常驻与稳定性 | 随前台/终端启动 | macOS `launchd` `ProcessType=Interactive` + `LegacyTimers=true` 独立常驻 + 10 年期 mTLS 证书 + 2 秒自动重连 |
| 桌面端增强 | 基础三群切换 | 极速切群（170–300ms）、Muse 后台内存超阈值静默重启、Codex 语音快捷切 Dot（免疫侧边栏滚动）、Electron 焦点与滞后选区自愈 |

---

## 二、目录与端口约定

全部运行态文件都位于仓库内已被 `.gitignore` 忽略的 `.ptt-runtime/` 目录，绝不污染 Git：

| 项目 | 路径 / 端口 |
|---|---|
| Android 模拟器端口 | `emulator-5588`（`-port 5588`） |
| 独立 ADB 服务端口 | `5059`（`ANDROID_ADB_SERVER_PORT=5059`） |
| Emulator gRPC 端口 | `127.0.0.1:8568`（双向 TLS 认证） |
| CommVM Profile 目录 | `.ptt-runtime/voice-lab/tx-profile`（含 `CommVM.avd`、`key`、`cert`、`images/`） |
| 定制 HAL 镜像目录（可选） | `.ptt-runtime/commvm-lite-mult2/images/system.img`（存在时 `CommAgent.app` 自动优先使用） |
| CommVM 实时取音开关 | `.ptt-runtime/avd-lab/use-live`（空文件，存在即默认开启 CommVM 模式） |
| 火山引擎 TTS Key（可选） | `.ptt-runtime/volcengine-api-key.private.txt`（仅存放 Key 字符串，`chmod 600`） |
| 双向语音配置 | `.ptt-runtime/reply-plan.json`（可在 `CommAgent.app` 界面直接可视化配置） |
| 目标应用配置 | `.ptt-runtime/targets.json`（可在「连接与音频 → 管理目标…」配置） |
| 持久化运行日志 | `.ptt-runtime/commagent.log`（自动按 2 MB 轮转） |

---

## 三、分步复现流程

### 步骤 1：克隆本分支并初始化基础环境

```bash
git clone -b feat/commvm-lite https://github.com/robinchen501/CommAgent.git
cd CommAgent

# 创建本地 Python 虚拟环境、安装依赖并下载 scrcpy-server v3.3.4
./tools/bootstrap.sh

# 确保 gRPC Python 依赖就绪（供 CommVM 双向语音使用）
.ptt-runtime/venv/bin/python -m pip install -q grpcio protobuf numpy
```

同时按 [AGENT-INSTALL.md](../AGENT-INSTALL.md) 的 Phase 2 完成：
1. 安装 **Telemic** 虚拟麦克风，并在「系统设置 → 声音 → 输入」设为默认输入设备；
2. 安装 **豆包输入法**，在「豆包设置 → 语音输入」中将麦克风设为系统默认 / `Telemic`，并把「免按语音听写」快捷键**手动改为 `左 Option + 右 Shift`**（豆包默认并非此组合键，需手动改成与 `CommAgent.app` 内置 `pressHandsFreeShortcut()` 一致；若想用其他组合键，修改 `tools/PTTSettings.swift` 中的 `pressHandsFreeShortcut()` 后重编即可）。

---

### 步骤 2：准备 Android 35 ARM64 SDK 与 `CommVM` AVD

1. 确保 Android 35 ARM64 系统镜像和 `emulator` / `platform-tools` 已安装到 `.ptt-runtime/voice-lab/api35/sdk`（若复用已有 SDK，做软链接即可）。
2. 初始化 `CommVM` AVD 到 `.ptt-runtime/voice-lab/tx-profile`（2–4 核、1536 MiB、540×960、210 dpi）：
   - 可参考 `tools/commvm/profile.rs` 创建空白 `CommVM` 配置，或用 `avdmanager` 创建后将 `config.ini` 调整为 `hw.lcd.width=540`、`hw.lcd.height=960`、`hw.lcd.density=210`、`hw.ramSize=1536`。
3. 生成 **gRPC Python Stub**（若 `.ptt-runtime/grpc_gen` 尚未生成）：
   - 使用 Android Emulator SDK 自带的 `emulator_controller.proto` 通过 `grpc_tools.protoc` 生成到 `.ptt-runtime/grpc_gen/`。
4. 创建 CommVM 模式标记文件：
   ```bash
   mkdir -p .ptt-runtime/avd-lab
   touch .ptt-runtime/avd-lab/use-live
   ```

---

### 步骤 3：生成 10 年期本机双向 TLS 证书（关键！）

> ⚠️ **注意**：切勿使用 1 天或 7 天短有效期证书，否则到期后 gRPC `8568` 会静默报 `FutureTimeoutError` 导致语音回传中断。务必签 **10 年（`-days 3650`）**！

```bash
PROFILE="$PWD/.ptt-runtime/voice-lab/tx-profile"
mkdir -p "$PROFILE"

cat > "$PROFILE/ssl.cnf" <<'EOF'
[req]
distinguished_name=dn
x509_extensions=ext
[dn]
[ext]
subjectAltName=IP:127.0.0.1
basicConstraints=critical,CA:TRUE
EOF

openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
  -subj /CN=localhost \
  -config "$PROFILE/ssl.cnf" \
  -keyout "$PROFILE/key" \
  -out "$PROFILE/cert"

chmod 600 "$PROFILE/key" "$PROFILE/cert"

# 核对有效期（应为 10 年后）
openssl x509 -in "$PROFILE/cert" -noout -dates
```

---

### 步骤 4：准备定制音频 HAL 镜像（1:1 复刻关键），或先用官方镜像起步

Android 35 官方模拟器自带的 `android.hardware.audio@7.1-impl.ranchu.so` 在长时间 gRPC `injectAudio` 发射时容易出现输入驱动断流或周期抖动。本分支的 34 小时+ 零断流、相关系数 `0.95–0.99` 效果，核心依赖于将定制后的 279 KB 开源音频 HAL（`fit.so`，`period_size_multiplier=2` / `buffer=320`）注入到你本机的官方 Android 35 ARM64 镜像副本中。

提供三种获取方式（按门槛从低到高）：

#### 方案 A-1：下载 279 KB 预编译 `fit.so` 一键注入（推荐，Mac 本机 5 分钟 1:1 复刻）

> 仓库 Release [`commvm-lite-v1.1-20261227`](https://github.com/robinchen501/CommAgent/releases/tag/commvm-lite-v1.1-20261227) 已直接附上编译好的单一 AOSP 开源音频模块 `fit.so`（`android.hardware.audio@7.1-impl.ranchu.so`，仅 **279 KB**，不含任何 Google 专有镜像或 APK）。在 Mac 上用你自己的官方 Android 35 ARM64 镜像（Google APIs rev. 9）执行下面命令即可 1:1 生成定制镜像副本（基于 APFS 写时复制，秒级完成）：

```bash
# 1. 下载 279 KB 开源音频 HAL 驱动并安装 ext4 镜像补丁依赖
mkdir -p .ptt-runtime/commvm-lite-mult2
curl -fSL https://github.com/robinchen501/CommAgent/releases/download/commvm-lite-v1.1-20261227/fit.so \
  -o .ptt-runtime/commvm-lite-mult2/fit.so
.ptt-runtime/venv/bin/python -m pip install -q dissect.extfs

# 2. 校验 SHA-256 并以 multiplier=2 注入到隔离副本目录
SDK_IMAGES="$PWD/.ptt-runtime/voice-lab/tx-profile/images"
DEST_IMAGES="$PWD/.ptt-runtime/commvm-lite-mult2/images"

PYTHONPATH=tools/commvm .ptt-runtime/venv/bin/python tools/commvm/stage_hal.py \
  "$SDK_IMAGES" \
  "$PWD/.ptt-runtime/commvm-lite-mult2/fit.so" \
  "$DEST_IMAGES" \
  c4d8115841e742ef0163c27f956b2d6dd36aca15fc631d3c123c74dd5f416f86 \
  --multiplier 2

# 3. 将 kernel / ramdisk / 属性文件等其余只读文件软链到新镜像目录
for f in "$SDK_IMAGES"/*; do
  base="$(basename "$f")"
  [[ -e "$DEST_IMAGES/$base" ]] || ln -s "$f" "$DEST_IMAGES/$base"
done
```

#### 方案 A-2：从 AOSP 15 源码完全自编译 `fit.so`（零信任完全自建）

> ⚠️ **硬件门槛**：需要一台 **x86_64 Linux** 构建机，至少 **400 GB 可用磁盘（区分大小写文件系统）** 和 **56–64 GB 内存**（拉取并编译 AOSP `android-15.0.0_r1`）。

1. 在 Mac 上打包最小源码包：`bash tools/commvm/pack_hal.sh`，将生成的 `hal.tar.gz` 上传到 Linux 构建机；
2. 在 Linux 构建机依次执行（以 `/data/commvm` 为专用数据盘）：
   ```bash
   bash linux_stage.sh check /data/commvm
   bash linux_stage.sh probe /data/commvm
   bash linux_stage.sh sync  /data/commvm
   bash linux_stage.sh build /data/commvm
   ```
3. 将编出的 `vendor/lib64/hw/android.hardware.audio@7.1-impl.ranchu.so` 拷回 Mac，用 `tools/commvm/fit_hal.py` 裁剪对齐长度得到 `fit.so`，再按上面 **方案 A-1** 执行 `stage_hal.py --multiplier 2` 注入你的官方 Android 35 镜像即可。

#### 方案 B：暂不换 HAL，直接用官方 Android 35 ARM64 镜像起步

如果暂时没有 `fit.so` 也没有 Linux 编译机，可以直接用官方 Android 35 ARM64 镜像（步骤 5 脚本在未检测到 `commvm-lite-mult2/images/system.img` 时会自动回退到 `$profile/images`）。整套双向语音、3.5s 首声、40s 连播、三群切换、语音切 Dot、Muse 内存自愈均可正常跑通，但长时间回传时可能偶发官方 HAL 录音断流（程序会自动触发重连恢复）。建议在模拟器首次开机后运行内置精简脚本关闭多余 Google 后台服务：

```bash
ANDROID_ADB_SERVER_PORT=5059 bash tools/commvm/debloat_emulator.sh emulator-5588
```

---

### 步骤 5：用 macOS `launchd` 独立常驻运行 `emulator-5588`（关键！）

> 为什么必须用 `launchd` 并开启 `ProcessType=Interactive` + `LegacyTimers=true`？
> 1. 防止终端或 IDE 重启时把模拟器连带杀掉；
> 2. 防止 macOS Apple Silicon 把后台模拟器降到低优先级 QoS 导致定时器合并、音频发包抖动。

1. 创建启动脚本 `.ptt-runtime/commvm-lite-mult2/run-commvm-5588.sh`（将 `<PROJECT_ROOT>` 替换为你的仓库绝对路径；若使用官方镜像，将 `-sysdir` 改为 `$profile/images`）：

```bash
#!/bin/zsh
set -euo pipefail
PROJECT_ROOT="<PROJECT_ROOT>"
cd "$PROJECT_ROOT"
profile="$PROJECT_ROOT/.ptt-runtime/voice-lab/tx-profile"
export ANDROID_HOME="$PROJECT_ROOT/.ptt-runtime/voice-lab/api35/sdk"
export ANDROID_AVD_HOME="$profile"
export ANDROID_ADB_SERVER_PORT=5059

SYSDIR="$PROJECT_ROOT/.ptt-runtime/commvm-lite-mult2/images"
if [[ ! -r "$SYSDIR/system.img" ]]; then
  SYSDIR="$profile/images"
fi

exec "$ANDROID_HOME/emulator/emulator" -avd CommVM -port 5588 \
  -sysdir "$SYSDIR" \
  -no-window -no-snapshot -no-audio -no-boot-anim -no-sim -no-metrics \
  -gpu host -cores 4 -lowram -memory 1536 -grpc 8568 \
  -grpc-tls-key "$profile/key" \
  -grpc-tls-cer "$profile/cert" \
  -grpc-tls-ca "$profile/cert"
```

```bash
chmod +x .ptt-runtime/commvm-lite-mult2/run-commvm-5588.sh
```

2. 创建 `launchd` 配置文件 `.ptt-runtime/commvm-lite-mult2/local.ptt.commvm5588.plist`：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>local.ptt.commvm5588</string>
    <key>ProgramArguments</key>
    <array>
        <string><PROJECT_ROOT>/.ptt-runtime/commvm-lite-mult2/run-commvm-5588.sh</string>
    </array>
    <key>ProcessType</key>
    <string>Interactive</string>
    <key>LegacyTimers</key>
    <true/>
    <key>RunAtLoad</key>
    <true/>
    <key>AbandonProcessGroup</key>
    <true/>
    <key>StandardOutPath</key>
    <string><PROJECT_ROOT>/.ptt-runtime/commvm-lite-mult2/boot.log</string>
    <key>StandardErrorPath</key>
    <string><PROJECT_ROOT>/.ptt-runtime/commvm-lite-mult2/boot.log</string>
</dict>
</plist>
```

3. 加载并启动模拟器：

```bash
launchctl bootstrap "gui/$(id -u)" .ptt-runtime/commvm-lite-mult2/local.ptt.commvm5588.plist

# 验证模拟器已启动且 ADB 5059 在线
.ptt-runtime/voice-lab/api35/sdk/platform-tools/adb -P 5059 devices
```

4. 首次登录小米对讲机（仅需一次）：
   - 安装小米对讲机 APK（`adb -P 5059 -s emulator-5588 install <intercom.apk>`）；
   - 临时用 `scrcpy -s emulator-5588`（`ANDROID_ADB_SERVER_PORT=5059`）打开画面，登录你的小号并加入你要调度的对讲群（如 `codex`、`Antigravity`、`muse`），授予麦克风权限后关闭 `scrcpy` 窗口即可（模拟器保持无窗口后台运行）。

---

### 步骤 6：配置语音合成（TTS）

支持两种方式，任选其一：

1. **火山引擎 Seed-TTS 2.0（推荐，音色最自然、首段 ~2 秒合成）**：
   - 将你的火山引擎 TTS API Key 写入 `.ptt-runtime/volcengine-api-key.private.txt`（单行纯文本，无多余空格）并设权限 `chmod 600`；
   - 在 `CommAgent.app → 双向语音` 中选择音色（如 `zh_female_xiaohe_uranus_bigtts` 或 `zh_female_vv_uranus_bigtts`）。
2. **macOS 本地语音（零 API Key、完全离线）**：
   - 在 `CommAgent.app → 双向语音` 中直接选择 `Tingting` 或 `Eddy (中文（中国大陆）)` 即可。

---

### 步骤 7：编译、签名并运行 `CommAgent.app`

> 建议先在「钥匙串访问」创建一张自签名代码签名证书（例如 `PTT Local App Signing`），这样每次更新代码重新编译后，macOS 的辅助功能权限不会失效。

```bash
PTT_SIGN_IDENTITY="PTT Local App Signing" ./tools/build_ptt_settings.sh
codesign --verify --deep --strict ./CommAgent.app
open ./CommAgent.app
```

首次启动后：
1. 在「系统设置 → 隐私与安全性 → 辅助功能」勾选 `CommAgent.app`；
2. 确认 **「连接与音频」** 页面已勾选 **「使用 CommVM 实时取音（无外放）」**，且能识别到当前群聊；
3. 按需配置：
   - **「连接与音频 → 管理目标…」**：绑定你的群名关键词与桌面 App（内置 Codex / Antigravity，可一键添加 Muse 等任意 App）；
   - **「连接与音频 → Muse 空闲内存过高时自动重启」**：建议勾选（默认阈值 `1.0 GB`，后台空闲 90 秒后自动静默重启释放内存）；
   - **「双向语音」**：为每个客户端开启回传并选择「按语音口令触发」（平时单向听写，喊出专属口令才把回复语音播报到对讲机）；
   - **「语音快捷指令」**：可自定义「在 Codex 中切换到 Dot 聊天」的别名（建议加上纯中文别名，如 `切换到Dot，打开助手`，用逗号或顿号分隔，豆包识别率远高于英文单词）；
4. 点击右下角 **「启动」**，看到日志出现：
   ```text
   CommVM 已绑定 · 双向 TLS 已连接 · 录音等待 300 毫秒
   Android 35 remote_submix 媒体音量：13/15
   READY · Android 35 实时取音（emulator-5588 → Telemic），等待群语音
   ```
   即表示全双工语音中继已就绪！

---

## 四、常见问题速查

| 现象 | 原因与解决方法 |
|---|---|
| `回传已跳过 · FutureTimeoutError` | 检查 `.ptt-runtime/voice-lab/tx-profile/cert` 是否过期（`openssl x509 -in cert -noout -dates`），按步骤 3 重签 10 年证书并重启 `local.ptt.commvm5588`。 |
| `Android 35 实时音频流断开` | 若只是 `adb/scrcpy` 瞬断，程序会在 2 秒内自动静默重连；若模拟器进程退出，执行 `launchctl kickstart -k "gui/$(id -u)/local.ptt.commvm5588"`。 |
| 长回复播报有轻微颤抖/电音 | 确认使用的是定制 `commvm-lite-mult2` HAL 镜像，且未在后台低优先级终端启动模拟器（应使用步骤 5 的 `launchd` `Interactive` 模板）。 |
| 喊「切换到Dot」豆包总听成「切换到到 / Doc」 | 在 **「语音快捷指令 → 在 Codex 中切换到 Dot 聊天」** 加上一个好识别的纯中文别名（逗号分隔），改完立即生效，无需重启监听。 |
| 长时间没说话后第一句开头几个字被吞 | 本分支已内置「空闲 ≥ 5 分钟冷启动自动多等 0.50s 喂给豆包」；另外语音回复触发词不限位置，放句尾（如「汇报新闻，一休哥，完毕」）也同样生效。 |
