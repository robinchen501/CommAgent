<p align="center">
  <img src="assets/CommAgent-banner.jpg" alt="CommAgent — Command Multiple AI Agents with a Walkie-Talkie" width="100%" />
</p>

# CommAgent

> **用实体对讲机 / 网络对讲语音，实时免按调度多个 macOS AI Coding Agent（Codex、Antigravity 及任意自定义桌面 Agent）。**

**中文** | [English](README_EN.md)

CommAgent 是一套运行在 macOS（Apple Silicon）上的语音中继与多 Agent 调度台。按下对讲机说话即可在目标 AI 客户端的原生输入框里**逐字实时上屏**，说一声「完毕」自动清除结束词并回车发送；对讲机切换不同群聊时，自动切群并路由到对应的桌面 Agent，且全程**无外放、不干扰 Mac / 远程桌面音频**。

> **小白零门槛安装（推荐）：直接把下面这句话发给你的 AI Agent（Antigravity / Codex / Claude Code / Cursor）即可让它替你一步步装好：**
>
> **单向稳定版（`main`）：**
> ```text
> 请帮我克隆 https://github.com/robinchen501/CommAgent ，严格按仓库内的 AGENT-INSTALL.md 一步步在我这台 Mac 上完成 CommAgent 的环境检测、依赖安装、Android 35 模拟器搭建与构建签名；每到需要我手动操作（如系统授权、安装 Telemic/豆包、登录小米对讲机）时停下来提示我，我完成后继续。
> ```
>
> **双向语音版（`feat/duplex-voice`，免服务器编译）：**
> ```text
> 请帮我拉取 https://github.com/robinchen501/CommAgent 的 feat/duplex-voice 分支，严格按仓库内的 docs/DUPLEX-SETUP.md「AI Agent 执行协议」在我这台 Mac 上完成双向语音环境搭建、预编译音频 HAL 注入（校验 SHA-256）、mTLS 证书与探针准备、构建签名；每到需要我手动操作时停下来提示我，我完成后继续。
> ```

---

## 双向语音分支说明（`feat/duplex-voice`）

> 本分支在 `main` 单向稳定版基础上增加了**全链路双向语音回传**能力；如果你只需要单向对讲机听写，建议直接使用 `main` 分支（100% 原版官方 Android 模拟器，零额外编译）。

### 新增能力
- **多 Agent 双向语音回传**：支持 **Codex（普通聊天 + Dot 动态双通道）**、**Antigravity（自动跟随当前聊天）**、**Muse（`com.meta.endo`）** 将最终回复合成语音并自动回传到来源对讲群。
- **Vibe Coding 按口令触发 & 分窗口专属触发词**：平时保持单向听写，仅在话里说出全局默认口令（如「语音回复」「播报一下」）或对应窗口专属词（Dot / Muse / 普通聊天各自独立配置、互不串扰）时才语音播报本轮回复；也支持切换为「每轮自动语音回复」或全双工「Dot 模式」。
- **Dot 主动提醒（定时/推送）**：可选开启 Dot 定时提醒自动语音播报，支持在「Dot 模式」和普通 Codex 动态双通道模式下工作。
- **火山引擎 TTS 2.0 + 本地离线兜底**：支持火山引擎大模型自然女声（软压限适配 8 kHz 对讲信道，支持 20～1000 字长回复按句流水线边合成边播报），未配置 Key 或网络异常时自动无缝回退 macOS 本地离线 `Tingting` 语音。
- **监听期间自动防休眠**：启动监听时自动阻止 macOS 闲置息屏/休眠，停止监听后自动释放。

### 开源透明与安全边界（为什么无需信任任何黑盒镜像）
1. **默认兼容原版官方模拟器**：本机未配置 `.ptt-runtime/voice-lab/tx-profile` 时，自动连接原版官方 `emulator-5566`（ADB `5039`）跑单向听写；配置后自动切换 `emulator-5588`（ADB `5059` / gRPC mTLS `8568`），也可通过 `COMMAGENT_ADB_PORT` / `COMMAGENT_EMU_SERIAL` 指定。
2. **绝不分发黑盒系统镜像**：双向语音底层沿用 **Google 官方原版 Android Emulator 与官方 Android 35 镜像**，仓库内不包含任何二进制镜像、APK 或账号数据。唯一改动是一个极小的开源 AOSP 音频 HAL 模块（仅修改 `device/generic/goldfish/audio` 下 `primary_device.cpp` / `talsa.cpp` / `util.cpp` 以对齐 8 kHz 录音周期），完整补丁校验、探针源码与一键准备脚本公开在 [tools/commvm/verify_hal.py](tools/commvm/verify_hal.py)、[tools/commvm/build_hal.sh](tools/commvm/build_hal.sh)、[tools/commvm/local_probe.c](tools/commvm/local_probe.c) 与 [tools/commvm/setup_duplex.sh](tools/commvm/setup_duplex.sh)，完整搭建步骤见 [docs/DUPLEX-SETUP.md](docs/DUPLEX-SETUP.md)。
3. **凭据与音频严格本地隔离**：
   - 模拟器 gRPC 使用本机自签双向 mTLS 证书且仅绑定 `127.0.0.1`；
   - 火山引擎 `X-Api-Key` 仅保存在 `.gitignore` 忽略的本机文件 `.ptt-runtime/volcengine-api-key.private.txt`（`0600` 权限），绝不写入配置文件或提交到仓库；
   - 全程保持 `-no-audio` 禁用宿主外放。

---

## 核心特性

- **实时逐字上屏**：基于 Android 35 模拟器无外放直取（`scrcpy` 原始 PCM）→ 纯输入虚拟麦克风 **Telemic** → **豆包输入法免按听写**，松开对讲键前文字即实时上屏。
- **零音频串台**：模拟器使用 `-no-audio` 禁止宿主外放，Mac 的扬声器、耳机、系统提示音与远程桌面（如 UU 远程）完全不受影响。
- **一目标一群 · 自动跟群切换**：
  - 按群名关键词自动路由到对应桌面 Agent（如 `codex` 群 → Codex，`Antigravity` 群 → Antigravity）。
  - 后台监听小米对讲机全群事件：在非当前群说话时自动切群、补播首句并把后续实时语音路由到新目标，各客户端草稿互不覆盖。
- **零代码扩展任意 Agent**：在 App 内点击 **「管理目标…」**，从正在运行的应用一键填入 Bundle ID 并绑定群名关键词，即可接入 Workbuddy、千问办公、豆包桌面端或 Chrome「安装为应用」的网页版 Agent。
- **120 秒长语音 & 语音快捷指令**：支持单次最长 120 秒连续口述（停顿容忍 4 秒 + 松手事件立即收尾），内置常用编辑口令与可选盲操作提示音（`Tink` / `Pop` / `Basso`）。
- **模拟器全生命周期集成**：App 内一键「启动模拟器」「打开对讲机（自动切到对讲页并进入目标群）」「关闭模拟器」。

---

## 工作原理

```text
实体对讲机 / 手机对讲
        │  网络对讲群语音
        ▼
Android 35 模拟器 (-no-audio, 端口 5566, ADB 5039)
  ├─ 小米对讲机（实时播放 AUDIO_USAGE_MEDIA + logcat 全群事件）
  └─ scrcpy 3.3.4 原始 PCM 直取（48 kHz）
        │
        ▼
tools/ptt_android_live.py（增益限幅 + 1.2× 温和追平 + 松手事件/滴声检测）
        │  UDP 127.0.0.1:47811
        ▼
Telemic（纯输入虚拟麦克风）──▶ 豆包输入法免按（左 Option + 右 Shift）
        │
        ▼
CommAgent.app（SwiftUI + Accessibility）
  ├─ 按当前群名自动前置并定位目标 Agent 输入框
  ├─ 逐字上屏 + 识别结束词 / 语音编辑口令
  └─ 自动退格清除结束词并回车发送
```

---

## 环境要求

- **系统**：macOS 13+（Apple Silicon M 系列推荐）
- **开发工具**：Xcode Command Line Tools（`xcode-select --install`）、Python 3.10+
- **必备软件**：
  1. **[Telemic](https://github.com/Telemic/Telemic)**（推荐 `0.8.0` 官方签名驱动，作为豆包专用纯输入麦克风）
  2. **豆包输入法 macOS 版**（在豆包设置 → 语音输入中：麦克风选 **`Telemic`**，开启免按快捷键 **`左 Option + 右 Shift`**）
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
   - 在 **豆包输入法设置 → 语音输入** 中：将麦克风显式设为 **`Telemic`**，开启免按听写快捷键 **`左 Option + 右 Shift`**。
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

- [AI Agent 自动安装剧本](AGENT-INSTALL.md)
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
