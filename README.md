<p align="center">
  <img src="assets/CommAgent-banner.jpg" alt="CommAgent — Command Multiple AI Agents with a Walkie-Talkie" width="100%" />
</p>

# CommAgent（`feat/commvm-lite` 双向语音精简版）

> **用实体对讲机 / 网络对讲语音，全双工调度多个 macOS AI Coding Agent（Codex / Dot、Antigravity、Muse 及任意自定义桌面 Agent）：说话实时逐字上屏，AI 回复自动合成语音回传到对讲机。**

**中文** | [English](README_EN.md) | **[CommVM Lite 完整复现指南](docs/COMMVM-LITE-SETUP.md)**

> **分支说明**：本分支（`feat/commvm-lite`）为 **无头精简模拟器 + 全双工双向语音** 版本（端口 `5588 / ADB 5059 / gRPC 8568 mTLS`），保留 `main` 分支为公开单向上屏基线版。

> **小白零门槛安装（推荐）：直接把下面这句话发给你的 AI Agent（Antigravity / Codex / Claude Code / Cursor）即可让它替你一步步装好：**
>
> ```text
> 请帮我克隆 https://github.com/robinchen501/CommAgent 并切换到 feat/commvm-lite 分支，严格按仓库内的 docs/COMMVM-LITE-SETUP.md（及 AGENT-INSTALL.md 基础依赖部分）在这台 Mac 上完成 CommAgent 的环境检测、依赖安装、10 年期 mTLS 证书、CommVM 精简模拟器（5588/5059/8568）、launchd 常驻、可选火山 TTS 与构建签名；每到需要我手动操作（如系统授权、安装 Telemic/豆包、登录小米对讲机、填入 TTS Key）时停下来提示我，我完成后继续。
> ```

---

## 核心特性

- **全双工双向语音（对讲机 ↔ AI）**：
  - **上行**：无头 Android 35 精简模拟器（`-no-window -no-audio -lowram -memory 1536`）直取 `scrcpy` 原始 PCM → **Telemic** → **豆包输入法免按听写**，松手前逐字上屏，说「完毕」自动发送。
  - **下行**：监听 Codex / Dot、Muse、Antigravity 回复，支持「按语音口令触发」（平时单向听写，话中带自定义口令才语音播报），通过 **火山引擎 Seed-TTS 2.0**（或 macOS 本地语音）经 gRPC `injectAudio` + 16-tap Blackman-sinc 时钟补偿回传到对讲机。
- **3.5 秒极速首声 + 40 秒连播打包**：长回复首段自动按句界切短（≤ 55 字）优先合成并开播，后台并发合成其余段落并自动在自然停顿处拼满至 35–42 秒/段，减少换气次数。
- **极速跟群切窗 & 零音频串台**：拧对讲机旋钮切群时 macOS 目标窗口 `170–300ms` 跟随切换；支持目标 App 被关闭时自动拉起并重连；全程 `-no-audio` 零外放，不干扰 Mac 扬声器与远程桌面。
- **34 小时+ 长期常驻自愈**：macOS `launchd` `ProcessType=Interactive` + `LegacyTimers=true` 独立托管模拟器、10 年期本机 mTLS 证书、`adb/scrcpy` 瞬断 2 秒静默重连、Muse 后台空闲内存超阈值（默认 1.0 GB）自动静默重启、Electron 窗口焦点与滞后选区自愈。
- **120 秒长语音 & 语音快捷指令**：停顿容忍 8 秒 + 5 分钟冷启动防吞句首，支持语音编辑草稿以及在 Codex 窗口内通过自定义语音别名一键切换到 Dot 聊天界面。

---

## 工作原理

```text
实体对讲机 / 手机对讲
        ▲  │  下行：TTS 语音经 gRPC injectAudio 回传发射（首段 ~3.5s，续段 35–42s）
        │  ▼  上行：网络对讲群语音
无头精简 Android 35 CommVM（launchd Interactive, 端口 5588, ADB 5059, gRPC 8568 mTLS）
  ├─ 小米对讲机（AUDIO_USAGE_MEDIA + logcat 全群/按键/松手事件）
  ├─ 上行：scrcpy 3.3.4 原始 PCM（48 kHz）→ ptt_android_live.py → Telemic → 豆包免按
  └─ 下行：live_reply.py + radio_tx.py（火山 TTS 2.0 / 本地 TTS + 16-tap sinc 补偿）
        │
        ▼
CommAgent.app（SwiftUI + Accessibility）
  ├─ 极速跟群切换目标 Agent（Codex / Dot、Antigravity、Muse 或任意自定义 App）
  ├─ 逐字上屏 + 语音快捷指令（删除/清空/撤销/切换到Dot）+ 触发词识别
  └─ 自动清除结束词并回车发送，监听回复并驱动语音回传
```

---

## 环境要求

- **系统**：macOS 13+（Apple Silicon M 系列推荐）
- **开发工具**：Xcode Command Line Tools（`xcode-select --install`）、Python 3.10+
- **必备软件**：
  1. **[Telemic](https://github.com/Telemic/Telemic)**（推荐 `0.8.0` 官方签名驱动，作为豆包专用纯输入麦克风）
  2. **豆包输入法 macOS 版**（在豆包设置 → 语音输入中：麦克风选 **`Telemic`**，并将「免按听写」快捷键**手动改为 `左 Option + 右 Shift`**，以匹配 `CommAgent.app` 当前内置模拟的组合键；若需改其他快捷键，可修改 `tools/PTTSettings.swift` 的 `pressHandsFreeShortcut()`）
  3. **Android 35 ARM64 模拟器**（Android Emulator + Google APIs Android 35 ARM64 镜像，AVD 名称 `PTTRealtime`，在模拟器内自行安装并登录小米对讲机）
  4. **目标 AI 客户端**：Codex（ChatGPT.app）、Antigravity 或任意自定义桌面应用

---

## 快速开始

### 1. 克隆仓库并初始化运行环境

```sh
git clone https://github.com/robinchen501/CommAgent.git
cd CommAgent

# 创建本地 Python 虚拟环境、安装依赖、下载 scrcpy-server v3.3.4 并检查环境
./tools/setup.sh
```

> 运行目录 `.ptt-runtime/`、生成的 `CommAgent.app` 及转写日志默认均在 `.gitignore` 中忽略，不会污染 Git 仓库。

### 2. 准备前置软件与 Android 35 模拟器

1. **安装 Telemic（纯输入虚拟麦克风）**
   - 前往 [Telemic Releases](https://github.com/Telemic/Telemic/releases) 下载并安装 `0.8.0` 官方签名驱动（`.pkg`）。
   - 安装完成后如在输入设备列表中未立即出现 `Telemic`，重启电脑或执行一次：
     ```sh
     sudo killall coreaudiod
     ```
2. **配置豆包输入法**
   - 安装 **豆包输入法 macOS 版** 并切换系统当前输入法为豆包。
   - 在 **豆包输入法设置 → 语音输入** 中：将麦克风显式设为 **`Telemic`**，并将免按听写快捷键**手动自定义为 `左 Option + 右 Shift`**（与 `CommAgent.app` 内置发送的组合键保持一致）。
3. **创建 Android 35 ARM64 模拟器（`PTTRealtime`）并安装小米对讲机**
   - 安装 [Android Studio](https://developer.android.com/studio)（默认 SDK 位于 `~/Library/Android/sdk`，CommAgent 会自动识别，也兼容项目内 `.ptt-runtime/avd-lab/sdk`），并在 Android Studio → *SDK Manager → SDK Tools* 勾选 **Android SDK Command-line Tools**。
   - 运行一键创建命令（自动下载 `platform-tools`、`emulator`、Android 35 ARM64 镜像并创建名为 `PTTRealtime` 的 AVD）：
     ```sh
     ./tools/setup.sh --install-avd
     ```
   - 点击 `CommAgent.app` 里的 **「启动模拟器」** 启动 `emulator-5566`（ADB 端口 `5039`），然后把你自行获取的小米对讲机 ARM64 APK 安装进模拟器并登录账号、建好对应群聊（如 `codex`、`Antigravity`）：
     ```sh
     ANDROID_ADB_SERVER_PORT=5039 ~/Library/Android/sdk/platform-tools/adb -s emulator-5566 install /path/to/xiaomi-intercom.apk
     ```

### 3. 编译并签名 `CommAgent.app`

```sh
./tools/build_ptt_settings.sh
```

- 首次在本地无证书时会使用临时签名（ad-hoc）；建议在钥匙串创建一枚自签名代码签名证书，并将其 40 位 SHA-1 指纹写入 `.ptt-runtime/signing-identity`，这样以后每次更新重建都不会掉 macOS 辅助功能权限。
- 若你是从 **GitHub Releases** 直接下载的预编译 `CommAgent.app`，首次打开前如遇 Gatekeeper 提示，可在终端执行一次：
  ```sh
  xattr -cr CommAgent.app
  ```

### 4. 授予 macOS 权限并启动使用

1. 打开 **系统设置 → 隐私与安全性 → 辅助功能**，添加并启用 **`CommAgent`**。
2. 双击打开项目根目录的 **`CommAgent.app`**。
3. 在 **「连接与音频」** 确认勾选 **「使用 Android 35 实时取音（无外放）」**。
4. 点击 **「启动模拟器」**（或 **「打开对讲机」**），App 会自动进入「对讲」页并打开目标群。
5. 点击底部 **「启动」**，待日志出现 `READY` 后，按住对讲机说话即可看到文字实时上屏，说完后单独说 **「完毕」** 自动发送。

---

## 语音快捷指令

在监听过程中单独说出以下口令即可直接编辑当前草稿：

| 语音口令 | 效果 |
| --- | --- |
| `完毕`（可在「转写参数」自定义） | 清除结束词并按回车发送 |
| `删除两个字` / `删掉三个字` / `删除N个字` | 向前删除指定字数 |
| `撤销上一句` / `删掉上一句` | 删除上一轮写入的内容 |
| `清空草稿` / `全部删除` | 清空当前已写入草稿 |
| `切换到Dot`（可在「语音快捷指令」自定义多别名） | 仅在 Codex 窗口生效：清除口令并自动切到 Dot 聊天界面 |

---

## 添加自定义 Agent（无需改代码）

1. 在小米对讲机里为新 Agent 新建一个群（例如群名含 `workbuddy` 或 `千问`）。
2. 先打开你要控制的桌面应用（网页版 Agent 可用 Chrome「安装为应用」生成独立桌面 App）。
3. 在 **CommAgent** 的 **「连接与音频」** 点击 **「管理目标…」** → 点 **「从正在运行的应用快速填入…」** 选择该应用 → 填入群名关键词 → **「添加并保存」**。
4. 配置自动保存在 `.ptt-runtime/targets.json`，下次在该群说话即自动切换并上屏。

---

## 常见问题

- **Mac 系统声音（默认输入/输出）需要改成 BlackHole 吗？**  
  不需要。在 Android 35 实时取音模式下，唯一必需的音频设置是**豆包麦克风 = Telemic**；Mac 默认输入/输出可以自由选耳机、音箱或远程桌面设备，完全隔离互不干扰。
- **更新重建 App 后按快捷键没反应 / 读不到输入框？**  
  请确保退出旧的 `CommAgent.app` 再打开新版；若未使用固定签名指纹（`.ptt-runtime/signing-identity`），请在「系统设置 → 辅助功能」中删掉旧条目后重新勾选新版 `CommAgent.app`。
- **为什么要使用 Android 35 模拟器而不是 BlueStacks？**  
  Android 35 镜像完整加载了 `r_submix` 音频模块，配合 `scrcpy 3.3.4` 可在 `-no-audio` 无外放状态下实时直取 PCM；BlueStacks 仅能在松手后读取语音缓存（仍保留作为备用兼容路径）。

---

## Roadmap

- [ ] 支持普通 Mac 麦克风 / 蓝牙耳机热键 PTT 模式（方便没有实体对讲机的用户直接体验）
- [ ] 内置更多主流桌面 AI / IDE 客户端预设（Cursor、Claude Desktop、Windsurf 等）
- [ ] `CommAgent.app` 界面英文多语言支持

---

## 更多文档

- **[CommVM Lite 完整复现与部署指南（本分支必读）](docs/COMMVM-LITE-SETUP.md)**
- [AI Agent 自动安装剧本（基础依赖）](AGENT-INSTALL.md)
- [CommVM 研发与 HAL 实验记录](tools/commvm/README.md)
- [详细使用说明](USAGE-MAC.md)
- [项目维护与技术交接](HANDOFF-PTT-CODEX-MAC.md)
- [工程经验复盘](LESSONS-LEARNED.md)
- [下一阶段规划](PLAN-NEXT-PHASES.md)

---

## 免责声明

本项目为独立开源工具，与小米 / 蜂语、字节跳动 / 豆包、OpenAI、Google 及其他第三方软件无任何官方关联。仓库不包含任何第三方商业软件、APK 或系统镜像，所有外部组件均由用户自行通过官方渠道合法获取并遵守其用户协议与 macOS 隐私规范。

---

## License

[MIT](LICENSE)
