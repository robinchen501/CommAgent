# CommAgent（Mac 对讲机语音调度多 AI Agent）· 项目维护交接

## 2026-12-27 CommVM Lite 正式版现状与接手入口

> 本仓库当前采用**双远端分支维护策略**：
> - **`origin/main`**（`v0.4.5`）：保留为公开非精简模拟器基线版（单向上屏），**未经明确指令勿将精简模拟器分支直接推到 `origin/main`**。
> - **`origin/feat/commvm-lite`**（对应本地 `main`，稳定标签 `commvm-lite-v1.1-20261227`）：当前生产运行的**无头精简模拟器 + 全双工双向语音版**。完整部署文档见 [docs/COMMVM-LITE-SETUP.md](docs/COMMVM-LITE-SETUP.md)。

### 当前生产运行基线（已验证 34 小时+ 连续零断流）

1. **模拟器托管**：无头 Android 35 ARM64 `CommVM`（`emulator-5588`，ADB `5059`，gRPC `8568` 双向 TLS，`-lowram -memory 1536 -no-window -no-audio`），由 macOS `launchd`（`local.ptt.commvm5588`，`ProcessType=Interactive` + `LegacyTimers=true`）独立托管。
2. **证书与镜像**：本机 mTLS 证书签发 **10 年有效期**（`-days 3650`，位于 `.ptt-runtime/voice-lab/tx-profile/{key,cert}`）；镜像优先使用定制 `fit.so + period_size_multiplier=2`（`buffer=320`）的 `.ptt-runtime/commvm-lite-mult2/images/`。
3. **双向语音与性能**：
   - 上行：`scrcpy 3.3.4` → `tools/ptt_android_live.py`（8 秒停顿容忍 + 5 分钟冷启动 `0.50s` 开麦等待 + 2 秒断线静默重连）→ `Telemic` → 豆包免按（需在豆包手动设快捷键为 `左 Option + 右 Shift`）→ `CommAgent.app`。
   - 下行：Codex / Dot、Muse、Antigravity 均支持「按语音口令触发」→ 火山 Seed-TTS 2.0 / 本地语音 → 首段 ≤ 55 字优先合成（~3.5s 出第一声）→ 续段后台并发合成并在自然停顿处拼满至 35–42s → `radio_tx.py`（16-tap Blackman-sinc `+5568 ppm` 补偿 + `PREPARED_TTL = 180s` + `650ms` 首段前导静音）→ gRPC `injectAudio`。
4. **桌面端加固**：三群极速切换（`170–300ms`）、`CURRENT_GROUP_RE` 自回声过滤、Muse 后台物理内存（`phys_footprint`）超阈值自动静默重启、Codex 语音快捷切 Dot（免疫侧边栏滚动）、启动/切群后首轮自动点击激活 Electron 输入框及滞后 `AXValue` 光标夹紧。

---

## 早期历史交接记录（2026-12-10 ~ 2026-12-11，保留供追溯）

更新于 2026-12-10 20:01（PST）。这是早期阶段的接手记录（应用已正式更名为 **`CommAgent.app`**，沿用原 `CFBundleIdentifier = local.ptt.test-settings` 与既有签名身份），覆盖设备与模拟器、曾试过的取音路线、转写与发消息、CommAgent App、构建签名，以及已踩过的坑。实时语音任务历史见 [Android 实时音频实验交接](#2026-12-10-android-实时音频实验交接)。详细分阶段执行规划见 [下一阶段执行规划](PLAN-NEXT-PHASES.md)，工程复盘见 [项目经验总结](LESSONS-LEARNED.md)；历史报告保留每轮实验的原始边界。

## 接手先做什么

1. 先查 Git 状态，确认使用的是项目根目录中的 PTT App。仅改 Python 时停止监听再点「启动」即可加载；改 Swift 或随包 helper 后重新构建并退出旧 App。
2. 核对 Telemic 麦克风与目标群。打开测试聊天，在 PTT App 点「启动」，等日志显示 READY。按住实体 PTT 说一句测试语音，松开并核对句首和尾字。第一轮先不要说「完毕」。
3. 若要测试按聊天 ID 提交，切换「软件辅助输入」并核对实际 UUID。旧分流和其他模式按各自的路由要求运行。不要并行启动两个监听。

## 「启动」使用 Telemic 的隔离路径

- 「启动」使用 App 自己管理的监听进程：BlueStacks 内小米对讲机的 AMR-NB 语音缓存 → 本机解码和重采样 → Telemic 纯输入 → 豆包免按 → 当前目标聊天草稿。「开始测试」与「软件辅助输入」仍使用原音频路径。
- 豆包的麦克风显式选 **Telemic**，快捷键为左 Option + 右 Shift；macOS 媒体和提示音保留在原扬声器或耳机上。首次安装 Telemic 需要管理员授权并重启音频服务。如果 UU 失声，重新连接后先播放普通 Mac 提示音做对照。本机官方 0.8.0 的驱动通过独立签名验证。0.8.1 的内附驱动在这台机器上未通过独立签名验证。
- 蓝叠只运行一个模拟器，小米对讲机打开目标群。「启动」时保存安卓媒体音量并设为零。「停止监听」、App 控制管道关闭或采集失败都会尝试恢复音量；模拟器断开时保存在本机，下一次连回同一个模拟器启动会先重试恢复。缓存文件名没有群标识，当前群名用于选择上屏目标。
- 原型真机对照中，UU 听到普通 Mac 提示音、听不到群语音；豆包开始收到 PCM 后约 1.62 秒首次上屏。此路径等缓存文件写入，不以滴声为触发。旧双 BlackHole 分流的现场数据保留在下方以便追溯。

### BlueStacks 实时取音排查

- 在本机 BlueStacks Android 13（API 33、arm64）测试了官方 scrcpy 3.3.4 Android 服务端。纯音频、无控制、无主机播放模式下，`audio_source=output` 在创建 `AudioRecord` 时失败（AudioFlinger `getInputForAttr -22`）；`audio_source=playback` 注册音频策略返回 `-1`。两条路径均没有收到 PCM。
- Android 的音频策略列出了 `r_submix`，但模块句柄是 0。系统日志报 `Unable to find audio module for submix`；镜像中仅找到策略 XML。这一镜像的标准捕获接口在当前配置下无法工作。未修改模拟器系统镜像。
- 静音复测中，小米对讲机音轨于 07:51:27 活跃，直至 07:51:43 才在同一秒观察到新缓存（17,698 字节）和音轨结束。该段发话途中未观察到缓存出现或增长。应用保留已验证的缓存 → Telemic 自动听写路线。

## 2026-12-10 Android 实时音频实验交接

### 已验证

- 现有 BlueStacks 的缓存转写仍运行在「已待命 · BlueStacks 已静音」。停止后会恢复音量。原链路已验证 UU 可听普通 Mac 声音，群语音通过 Telemic 送给豆包。实体 PTT 复测发现约 16 秒发话期间没有新缓存，音轨结束同一秒才出现文件。
- 独立启动了 **Android Emulator 37.4.3、Google APIs Android 35 ARM64 rev. 9**。新实例名称是 **PTT Realtime Audio Lab**，AVD 为 `PTTRealtime`，ADB 序列号为 **`emulator-5566`**，使用本机 ADB 服务端口 **5039**。BlueStacks 是 **`emulator-5554`**。5039 的设备列表也会看到 BlueStacks，因此涉及安装、转发、Shell 的命令必须显式指定序列号。
- 新镜像的 Android 音频策略显示 `r_submix` 模块句柄为 **18**，实际加载成功。官方 scrcpy 3.3.4 服务端以只收音频、原始 PCM、`audio_source=output` 模式启动成功。新实例用 `-no-audio` 禁止宿主音频。Android Chrome 本地测试页播放 660 Hz 音频时，主机上的 ADB 音频流实测两次峰值 **818**（16 位 PCM）。这验证了合成音实时取音，尚未验证新实例中的群语音或 UU 对照。
- 从本机 BlueStacks 复制了已安装的小米对讲机的 **单 APK，ARM64**，并成功安装到实验实例。新实例的 App 启动到了隐私协议页。只复制了 APK，未复制账号、群配置、聊天记录或应用数据。已请 Robin 在新实例里自行确认协议、登录及进入 codex 群，尚未收到完成确认。
- Google SDK 仓库元数据中的 SHA-1 已用于核验模拟器和镜像，分别为 `3021ce634bac69d983560e1df57e0dc931d4c275` 与 `16f5bceca236b2737008977c4aaf826e46a8de7d`。Genymobile 官方 scrcpy 服务端已比对发行版 SHA-256 `8588238c9a5a00aa542906b6ec7e6d5541d9ffb9b5d0f6e1bc0e365e2303079e`。 [Android Emulator 命令行](https://developer.android.com/studio/run/emulator-commandline) · [scrcpy v3.3.4](https://github.com/Genymobile/scrcpy/releases/tag/v3.3.4)

### 本机实验目录与复现

实验文件都在忽略目录 **`.ptt-runtime/avd-lab/`**，其中有 SDK、AVD、APK、日志、合成音页面和只测电平的 `probe.py`。scrcpy 服务端在 `.ptt-runtime/scrcpy/scrcpy-server-v3.3.4`。交接时独立模拟器仍在运行，临时 HTTP 和 ADB 音频转发已结束。不要把实验 APK、镜像、缓存音频或账号数据提交到 Git。

如需重开新实例，从项目根目录运行：

```sh
lab="$PWD/.ptt-runtime/avd-lab"
env ANDROID_HOME="$lab/sdk" ANDROID_SDK_ROOT="$lab/sdk" \
  ANDROID_AVD_HOME="$lab/avd" ANDROID_USER_HOME="$lab" \
  ANDROID_ADB_SERVER_PORT=5039 ADB_SERVER_SOCKET=tcp:127.0.0.1:5039 \
  "$lab/sdk/emulator/emulator" -avd PTTRealtime -port 5566 -no-audio \
  -no-boot-anim -gpu swiftshader_indirect
```

读取电平可从项目根目录运行 `python3 -u .ptt-runtime/avd-lab/probe.py`。脚本显式使用 5039 与 `emulator-5566`，临时推送 scrcpy 服务端并使用 ADB 分配的本地 TCP 端口。没有主机播放器，也没有保存 PCM。退出时清理转发和临时 JAR。

### 实测验收进展（2026-12-10 08:38）

1. **真实群语音实时取音（松手前）已通过**：Robin 在 `emulator-5566` 登录小米对讲机并进入 `codex` 群（`TalkActivity`）后，复测 `dumpsys audio` 确认小米对讲机以 `USAGE_MEDIA`（`AudioTrack`, 8 kHz 单声道）在发话全过程实时播放。`remote_submix(8000)` 初始继承 `default` 音量 `5/15`（约 -32 dB），在 `scrcpy` 激活状态下用 `KEYCODE_VOLUME_UP` 调至 **`13/15`** 后，`probe.py` 在 `08:21:06–08:21:12` 持续每秒抓到实时非零 PCM（峰值最高 **2432**），远在松开实体 PTT 之前。
2. **scrcpy → Telemic 实时转发与松手前上屏已通过**：
   - 新增 [tools/ptt_android_live.py](tools/ptt_android_live.py)：从 `emulator-5566`（端口 5039）拉取 scrcpy 3.3.4 原始 PCM（48 kHz 双声道 s16le），转换为 48 kHz 单声道 float32（3.5× 增益、±0.95 限幅），保留 360 ms 预缓冲，按 10 ms（1920 字节）实时节奏经 UDP `127.0.0.1:47811` 送入 Telemic，检测到连续 1.5 秒静音后停止追加新静音帧并排空队列，发送 `PTT_DIRECT_END` 自动退出豆包免按。
   - 在 [tools/ptt_telemic.py](tools/ptt_telemic.py) 加入本机实验开关 `.ptt-runtime/avd-lab/use-live`：存在该文件时「启动」自动走 Android 35 实时取音，删除该文件即回退旧 BlueStacks 缓存路径（无需重编 App）。
   - 连续 4 轮实测稳定（`08:34:41–08:36:06`）：每轮首帧到送入 Telemic 稳定 `0.66–0.68 s`，首帧到首次上屏 `3.18–4.06 s`（松手前即逐字上屏），每轮均在 1.5 s 静音后 `0.48 s` 内自动按 `左 Option + 右 Shift` 退出免按、写入完整叠字并回到待命。
3. **UU 音频隔离对照已通过**：全程保持 `emulator-5566` 的 `-no-audio` 且关闭旧 BlueStacks，实测播发普通 Mac 提示音（`Glass.aiff` / `Ping.aiff`），Robin 确认 **UU 可清晰听到 Mac 提示音，且完全听不到群语音**。
4. **转正三件套已落地（纯 Python，无需重编 App）**：
   - [tools/ptt_android_live.py](tools/ptt_android_live.py)：建立 scrcpy 流后自动检查并保底 `remote_submix(8000)` 音量 ≥ 13/15（防止重启 AVD 回落到 5/15）；流式发送期间接入 `PTTChime` 879 Hz 松开滴声检测，识别到松手滴声时立即削掉滴声帧并排空末尾人声退出豆包免按（未命中时自动兜底 1.5 秒静音收尾）。
   - [tools/ptt_group_channel.py](tools/ptt_group_channel.py)：存在 `.ptt-runtime/avd-lab/use-live` 时优先从 `emulator-5566`（5039 端口）读取当前群名，已实测在 BlueStacks 关闭状态下返回 `{"name": "codex"}`，恢复「自动（按当前群名）」路由。

### 下一步待办

- **优化 1–5 已于 `6e4d587` 及最新提交落地**：
  1. 实时首字延迟优化（`DOUBAO_ARM_LEAD_SECONDS = 0.28 s`、`1.20×` 温和追平缓冲、句首 879 Hz 按下滴声剥离）；
  2. App 内可自定义开关「播放发送与异常提示音」（含试听，发送成功 `Tink`、切群 `Pop`、失败/跳过 `Basso`）；
  3. App 内正式开关「使用 Android 35 实时取音（无外放）」与一键「启动模拟器」按钮；
  4. `scrcpy` 断流指数退避自动重连 + `remote_submix` 音量自动保底；
  5. **多群自动跟随（方案 B，阶段 2a–2d）**：实测小米对讲机在非当前群来语音时会在 `logcat`（`LogUtils-A`）实时输出 `MediaHelper onSpeakEvent :SpeakEvent{... _groupName='...', sid=..., _speakType=MEMBER_STARTED}`，并在松手后约 0.8 s 自动完成缓存下载（`ExternalMsgHelper taskEnd... /cache/speech/<sid>, cause: COMPLETED`）。现已接入后台 `GroupFollowMonitor`、基于实时 XML `tv_name` 的零硬编码切群（`codex` ↔ `Antigravity` 双向已验证通过）、`PTT_SWITCH_GROUP:<group>` 自动切换上屏目标（保留两客户端各自草稿）以及切群首条语音自动补播。
- **最新已验收能力（`v0.3.1` → `6feb623`）**：
  - 支持 **120 秒长语音**（停顿容忍 `4.0 s` + `MEMBER_STOPED` / `STOP_PLAYING` 松手即停），已在 Antigravity 60 秒与 Codex 30 秒实机通过；
  - SwiftUI 日志页改为 180 行 `LazyVStack` + 「复制日志」按钮，消除长日志卡顿；
  - 支持**零代码添加任意桌面 Agent**（`.ptt-runtime/targets.json` + 「管理目标…」弹窗，群名关键词热加载）；
  - 模拟器全生命周期集成（一键「启动模拟器」「打开对讲机」「关闭模拟器」，拉起对讲机后自动点击底部「对讲」页并进入目标群）；
  - 应用与磁盘包正式更名为 **`CommAgent.app`**（保留原 Bundle ID 与签名）。

## 2026-12-10 本轮进展与未解决问题（接手优先读）

### 已完成并实测

| 提交 | 内容 | 实测 |
| --- | --- | --- |
| cca6630 | 新增 Antigravity 目标（`com.google.antigravity`）。「连接与音频」页新增「目标客户端」：自动（按当前群名）/ Codex / Antigravity。群名含 `antigravity` 或 `codex`（不分大小写）时自动匹配。[ptt_group_channel.py](tools/ptt_group_channel.py) 兼容 `127.0.0.1:N` 设备。实时打字模式不再打印误导的 `Target Codex chat` | BlueStacks「Antigravity」群 → Antigravity 输入框上屏、说「完毕」删字并回车，已通过 |
| cca6630 | Antigravity（Electron）退格后 `AXValue` 缓存不刷新，但光标已正确回退。对 Antigravity 改用 `AXStringForRange` 读实时文本，并在「输入框仍聚焦且光标逐字严格回退」时接受缓存滞后；删字口令后记录 `staleAntigravityDraft` 映射，避免下一句增量识别错位。Codex 路径不变 | 同上 |
| d323db7 | [ptt_to_codex.py](tools/ptt_to_codex.py) 的 `PTTChime` 重写为 5 ms 步进、40/60 ms 双滑动窗 FFT 频带占比检测（主峰 855–902 Hz、±6 bin 带内占比 ≥0.80、带外 <0.06）。不再依赖上一轮「已松开」才启用短滴声匹配；收尾后 0.30 s 防抖；听写开始 12 帧内不检测松开。未命中按下滴声时日志打印前导频谱诊断 | Antigravity 群连续两轮（含 READY 后首句）按下、松开均命中 |

### 已提交但待验证的改动（`7faf049`）

- [PTTSettings.swift](tools/PTTSettings.swift)：对 Codex 也调用 `AXManualAccessibility` + `AXEnhancedUserInterface`；手动选框期间每 0.5 s 唤醒前台 App 的 Web 辅助功能树；聚焦子元素时向上找可编辑祖先；DOM 遍历上限 1200；定位失败时日志打印 `前台=…, 窗口=…, 焦点=…` 诊断。已重建并沿用原签名校验通过，但尚未解决 Codex 36969 焦点为空的问题。
- [ptt_group_channel.py](tools/ptt_group_channel.py)：读不到设备时自动 `hd-adb connect 127.0.0.1:5555` 一次（已验证能读到群名）。

### 未解决问题（按优先级）

1. **Codex 群回归失败：无法定位 Codex 输入框（阻塞）。** ChatGPT.app（`com.openai.codex`，版本 26.1204.51411，内部 build 36969）在 01:19 被 Sparkle 自动更新并重启。之后「启动」与「手动选择输入框」都失败。最新诊断：`前台=ChatGPT(com.openai.codex), 窗口=1(focused=true), 焦点=nil`，即窗口可见但 `AXFocusedUIElement` 为空，加了 `AXManualAccessibility` / `AXEnhancedUserInterface` 后仍为 nil。建议排查顺序：
   - 先确认 PTT App 的辅助功能授权仍有效（本轮多次重建，签名身份未变，但仍需看系统设置）；
   - 用独立探测工具（参考 scratch 中 `probe_antigravity_ax.swift` 思路，需在有辅助功能授权的进程中跑）遍历 Codex 窗口 AX 树，确认新版是否仍暴露 `AXTextArea`、placeholder 文案是否变化（旧匹配为「和 Codex 一起工作」「work with codex」「ask codex」）；
   - 若新版输入框改为 contenteditable 且不报告焦点，考虑用 `AXFocusedUIElement` 以外的方式（窗口内 hitTest、`AXSelectedTextMarkerRange`）或回退到旧版 Codex；
   - 不要用硬编码坐标盲点。
2. **Codex 群完整回归未做**：按下/松开滴声、上屏、「完毕」发送、删字口令在 Codex 上需重测，确认新滴声算法与 Antigravity 改动无回归。
3. **豆包把「完毕」误识别为「关闭」**（00:04 实测一次）。目前不做相似音映射；如频繁出现，考虑可配置的结束词别名，需防误发。
4. **Antigravity 的 AX 适配基于实测推断**：缓存滞后仅在单轮测试中观察到，长段、多段续写、撤销口令在 Antigravity 上未系统验证。
5. **滴声新算法仅在一台对讲机、两轮实测**：误触发（如群内他人语音含 ~880 Hz 长音）与 24 小时待命未测。
6. 交接中原有遗留项仍有效：补听期间收新段、迟到文字防重复、长时待命、SoundSource 试用版 20 分钟加噪、「清空草稿」偶发「快捷指令未完成」（Antigravity 上已修一种原因，Codex 上未复查）。

### 下一阶段规划（用户已拍板，按顺序执行）

完整任务拆解、涉及文件、验收标准与止损门禁见 **[PLAN-NEXT-PHASES.md](PLAN-NEXT-PHASES.md)**。核心决策摘要：
- **用户硬性约束**：保留在 Codex、Antigravity **各自界面逐字上屏**（不改为 PTT 内草稿 + CLI/API 发送）；保留**「一目标一群」+ BlueStacks 自动跟随（方案 B）**（不改为单群口令切换）；转写继续使用豆包输入法。
- **执行顺序**：
  - **阶段 0（阻塞，先做）**：止血恢复 Codex（`com.openai.codex` 26.1204.51411 / build 36969）输入框定位与全量回归，评估固定版本或关闭后台自动更新。
  - **阶段 1**：按 App 拆分 `TargetAdapter`、5 级定位兜底、App 版本变更感知、随包 AX 探测 helper 入库、统一退格与编辑确认。
  - **阶段 2**：多群自动跟随（先做 2a 被动信号可行性实测并落盘结论，确认有可靠信号后再做 2b ADB 控件切群、2c 首句保障、2d 路由与草稿隔离）。
  - **阶段 3**：本机短采集真实 BlackHole 2ch 样本（不入库）并补全 `PTTChime` / `monitor_hands_free` / 命令缓冲自动化测试；统计并评估「完毕 → 关闭」类误识别。
  - **阶段 4**：解决 SoundSource 试用版 20 分钟加噪限制、完成补听/迟到文字与 24 小时待命验收，最终打 `v0.2.0` 标签。

### 稳定版标签

当前稳定里程碑标签为 **`v0.3.1`**（此前为 `v0.3.0` / `v0.2.0` / `v0.1.0`）。已实测通过：
- **Antigravity 与 Codex 双向自动切群跟随 + 实时逐字上屏**：`Antigravity → Codex`（87 ms 切目标）与 `Codex → Antigravity`（77 ms 切目标）均实测通过；
- **超长多句语音**：Antigravity 连续 60 秒新闻播报与 Codex 连续 30 秒新闻播报均完整落字、零中途截断、松手 `0.7–1.0 s` 内完成收尾待命；
- **长时运行与响应优化**：日志改为 `LazyVStack` 懒加载（消除多轮后主线程 2.5 s/行卡死，含「复制日志」）、Antigravity 退格删字提速 10 倍（0.35 s 删 9 字）、`MEMBER_STARTED` / `MEMBER_STOPED` 双事件驱动、空按 `0.35 s` 极速复位、`scrcpy` 断流自动重连、自定义 `Tink`/`Pop`/`Basso` 提示音及一键启动模拟器。

## 当前版本和实机配置

当前功能基线为 **`v0.3.1`**，部署的是支持 **Android 35 无外放实时取音 + Telemic + 多群自动跟随 + 120 秒长语音** 的签名版 App（同时也保留 BlueStacks 缓存与传统 BlackHole 测试路径）。现场主用豆包输入法的实时打字；用户已明确要求这个模式不要改用本地模型。

| 部件 | 实测配置 |
| --- | --- |
| 主用模拟器（实时无外放） | Android Emulator 37.4.3（Google APIs Android 35 ARM64，`PTTRealtime`，`emulator-5566`，ADB 端口 `5039`，`-no-audio` 无宿主外放，`remote_submix` 音量自动保底 ≥ 13/15），经 `scrcpy 3.3.4` raw PCM 实时送入 Telemic |
| 备用模拟器（旧路径） | BlueStacks Air（`emulator-5554`），支持静音读取 AMR-NB 缓存送 Telemic，或旧双 BlackHole 测试路径 |
| macOS | 默认媒体及系统提示音保留在原扬声器或耳机（如 `HUAWEI AM08`），不与群语音混音；UU 仅听普通 Mac 声音 |
| 豆包 | 麦克风显式选 **Telemic**。免按用左 Option + 右 Shift，Fn 为传统补听长按听写 |
| PTT App | 选「豆包输入法（自动）」，「连接状态」开启「使用 Android 35 实时取音（无外放）」，支持一键「启动模拟器」（开机自动拉起小米对讲机）、「打开对讲机」与「关闭模拟器」；「目标客户端」默认「自动（按当前群名）」，支持点「管理目标…」零代码增删任意桌面 Agent（配置存 `.ptt-runtime/targets.json`，Swift 与 Python 热加载共读）；可按需开关「播放发送与异常提示音」，点击「启动」 |
| 目标客户端 | Codex（`com.openai.codex`，`/Applications/ChatGPT.app`，26.1204.51411 / build 36969，当前 AX 焦点待复查）与 Antigravity（`com.google.antigravity`，2.39.0，已验证全链路通过） |

接手时先确认模拟器实际处于目标群（当前为 `codex` 或 `Antigravity`）。曾遇到 BlueStacks 进程在运行，但前台是应用中心，PTT 收到零音频。可单独核对群语音能否自动播放。本机 ADB 常以 `127.0.0.1:5555` 连接，[ptt_group_channel.py](tools/ptt_group_channel.py) 现已同时兼容 `emulator-\d+`、`127.0.0.1:\d+` 与 `localhost:\d+`，并在无设备时自动执行一次 `hd-adb connect 127.0.0.1:5555`。群名显示失败与音频取不到是不同问题。模拟器内部使用媒体音量的其他音源仍可进入 2ch，群名本身不能给 PCM 标记来源。

### 独立通道如何工作

BlueStacks → BlackHole 2ch → PTT 持续采集、滴声识别和缓存 → BlackHole 16ch → 豆包 → 目标客户端（Codex / Antigravity）输入框草稿。补听写 16ch，2ch 继续采集下一条；共享回环旧模式仍会在回放时暂停同设备采集。

- 双通道实现见提交 7062e7f。[采集工具](tools/capture_blackhole.swift)以 capture_ptt_input 名称随 App 构建。[专用输出工具](tools/play_doubao_feed.swift)把立体声 PCM 送到 16ch 前两路。[豆包模块](tools/ptt_doubao.py)的 LiveAudioFeed 使用后台写入队列。[监听入口](tools/ptt_to_codex.py)的 buffer_capture 在补听时持续接收 2ch。
- 滴声识别见监听入口的 `PTTChime` 与 `monitor_hands_free`。采到的按下、松开声主频约 879 Hz，通常 60–100 毫秒。典型按下有约 ±35 Hz 的侧峰，松开近似纯音；个别按下也近似纯音。普通人声默认连续有效 160 毫秒才触发，别为滴声把所有短声的门槛一起降下来。
- 演进记录：早期提交 `4031d1c`、`d932e06`、`841cf87`、`04de3ff` 引入松开结束与 60 秒配对窗口；最新提交 **`d323db7`** 重写为 **5 ms 步进、40/60 ms 双滑动窗 FFT 频带占比检测**（主峰 855–902 Hz、±6 bin 带内占比 ≥0.80、带外 <0.06），不再依赖上一轮松开才启用短滴声，收尾后 0.30 秒防抖，听写开始 12 帧内不检测松开，并剔除按下残留尾音与松开滴声；未命中按下滴声时日志打印前导频谱诊断。滴声漏判回到人声触发，松开漏判回到默认 3 秒静音退出。松开只结束听写，说「完毕」才提交。
- 实时打字绑定当前选定的目标客户端窗口（Codex 或 Antigravity）。切到前台与获得输入框焦点是两步；窗口最小化恢复时可能需要重新定位已失效的 AX 输入框（相关修复 `30349b7`、`c8a07b2`、`cca6630`）。Antigravity（Electron）退格后 `AXValue` 缓存可能滞后，已通过 `AXStringForRange` 与严格光标回退确认适配。App 明确返回跳过本段时，会等静音后恢复待命；底层进程或确认通道故障仍可能退出。历史曾实际待命约 6 小时 25 分钟后，下一次听写启动失败导致旧版退出。

### 现场验收和剩余问题

| 项目 | 已验证和待验证范围 |
| --- | --- |
| 双通道隔离 | 本机合成测试音写入 16ch，2ch 未测到该测试音。真实群语音也已从 BlueStacks 经 2ch、16ch 送到豆包并上屏。未做 Mac 系统提示音的完整反向对照 |
| 连续三轮实体 PTT | 当日 21:58 三轮均由滴声提前唤起，第三轮用上一轮松开状态配对；松开到实际结束约 0.62–0.63 秒，苹果、香蕉、葡萄的尾字都保留。第二和第三轮的句首正确，第一轮落成「今年最后是苹果」，当时无原始录音，原因未定 |
| 实体 PTT 句首定位 | 后续同时采集 2ch 源与 16ch 豆包入口。测试句「第一轮，红色火车，最后是苹果」完整落字。对齐后句首相关度 0.995，中段 0.996、尾段 0.997，起音弱声也能在两路对上。这一轮未复现错字，未再改参数。临时录音已删除 |
| 补听与长时间运行 | 模拟通过补听第一段期间收第二段且按序转写，实机尚待验证。尚无 24 小时通过记录 |
| 草稿编辑 | 最近一次「清空草稿」实机日志有「快捷指令未完成 · 草稿已备份」，尚未定位原因。复查时先取回备份，再查光标及选区，不要放宽输入目标检查 |

开发优先级按上方「下一阶段规划」及 [PLAN-NEXT-PHASES.md](PLAN-NEXT-PHASES.md)（阶段 0 → 4）执行。复现句首错字时的排查约定：只录一条测试句，在 2ch、16ch 同时短采集，并留对应日志时间。2ch 缺字先查实体对讲和模拟器播放；2ch 有而 16ch 缺字再查预录、滴声剔除和转发；两路都能听到句首但落字错，再查豆包。波形对齐只说明音频是否到达，不能单独证明识别结果。分析后清理临时音频，真实录音和聊天资料留在本机。

## 架构与交付内容

```text
实体对讲机 → 小米对讲机群（codex / Antigravity）
                     ↓
  Android 35 无外放模拟器（emulator-5566, -no-audio）+ logcat 跨群监听
                     ↓
  scrcpy 3.3.4 实时原始 PCM（48kHz s16le）→ 转换 + 滴声剔除 → Telemic 纯输入
                     ↓
  PTT App 管理会话、自动切群/切换上屏目标、轻提示音反馈与豆包免按握手
                     ↓
  豆包在已确认的目标输入框逐字上屏（Codex / Antigravity）→ 删结束词并按回车
```

| 入口 | 维护内容 |
| --- | --- |
| [tools/PTTSettings.swift](tools/PTTSettings.swift) | SwiftUI、设置、模式互锁、Android 35 实时模式开关与一键启动模拟器、目标客户端选择与自动切群响应、自定义轻提示音、输入框定位、豆包按键、草稿核对和恢复 |
| [tools/ptt_android_live.py](tools/ptt_android_live.py) | Android 35 `scrcpy` 原始 PCM 实时拉流、`remote_submix` 音量保底、0.28 s 起播与 1.20× 温和追平、879 Hz 滴声剔除与松开收尾、断流自动重连、`logcat` 多群自动跟随与首条缓存补播 |
| [tools/ptt_telemic.py](tools/ptt_telemic.py) | Telemic UDP 封包、AMR-NB 解码、BlueStacks 静音缓存回退路径，以及向 `ptt_android_live.py` 的模式路由 |
| [tools/start_codex_voice.sh](tools/start_codex_voice.sh) / [tools/ptt_to_codex.py](tools/ptt_to_codex.py) | 使用项目 venv，管理监听独占锁、采集、滑动窗 `PTTChime` 滴声识别、切段、免按收尾队列、本地模型和 CLI 提交 |
| [tools/ptt_command_buffer.py](tools/ptt_command_buffer.py) | 结束词、草稿缓冲、中文与阿拉伯数字口令解析。原生输入方式也用它分类，实际编辑由 Swift 完成 |
| [tools/ptt_doubao.py](tools/ptt_doubao.py) / [tools/doubao_hotkey.swift](tools/doubao_hotkey.swift) | 豆包预检、音频回放、辅助功能和按键探测，App 随包签名 helper |
| [tools/capture_blackhole.swift](tools/capture_blackhole.swift) / [tools/play_blackhole_sample.swift](tools/play_blackhole_sample.swift) | 48 kHz、双声道、Float32 PCM；供传统测试模式与历史双 BlackHole 路径使用 |
| [tools/ptt_group_channel.py](tools/ptt_group_channel.py) | 读取当前群名（兼容 Android 35 `emulator-5566` 与 BlueStacks `hd-adb` 自动重连），以及基于实时 XML 控件的零硬编码切群（`switch_lab_group`） |
| [tools/build_ptt_settings.sh](tools/build_ptt_settings.sh) | 构建 App 与 helper，沿用签名、校验后复制到项目根目录 |
| [tools/ptt_listener.py](tools/ptt_listener.py)、[tools/capture_bluestacks_audio.swift](tools/capture_bluestacks_audio.swift)、[tools/capture_process_tap.swift](tools/capture_process_tap.swift) | 历史 ADB 缓存、ScreenCaptureKit、Core Audio 进程 Tap 实验，供研究 |

## 模拟器、项目边界和取音经验

- 已测环境为 Apple Silicon Mac mini M4、24 GB、macOS 27.2.1（26B131）、BlueStacks Air 5.21.795.7549、官方小米对讲机 2.24.20（`com.ifengyu.intercom`）。模拟器安装和 APK 签名证据在历史报告里。登录、验证码和 macOS 授权由用户处理。Android 首选语言已按用户要求设为简体中文。实体对讲机的蓝牙直连或透传未验收。
- 先验证小米群收到语音，再验证自动播放，最后验证 BlackHole 确实得到非静音帧。这三步各有独立故障。共享回环的旧路线要求默认媒体、提示音和豆包输入均使用 BlackHole 2ch。独立路线按上节配置，当前输入源仍需切到豆包。
- 「当前通道」是群名状态显示。只读查询要求本机只有一个可用的 BlueStacks 模拟器设备，并停在小米群聊页面；读不到时在群页面点「刷新通道」。当前群名既不能证明有声音，也不会过滤回环音频。PTT App 可以显示模拟器运行状态、检查音频及打开声音设置。模拟器 CPU、内存、帧率、群切换和应用内功能目前仍由模拟器操作。
- ADB 普通 shell 曾读到一条公开缓存并完成解码转写。随后新到的三条语音在界面可见、能点播，外部 `cache/speech` 仍无新增。私有目录权限不足。网关连通性曾异常，但可正常点播的证据不足以把缓存行为归因于网关。继续排查时别把「ADB 连上」或「旧文件可读」当作增量监听成功。
- ScreenCaptureKit 应用过滤试录近静音，试过 BlueStacks 进程 Tap，设备启动后仍有零回调的实测。BlackHole 路线后来验证了实际群语音和自动播放，并成为当前运行依赖。共用回环的代价是音频没有进程、群、发言者身份；群名展示无法补上这项信息。
- 资源数据只做过短测。初轮报告的进程 MEM 约 8.5 GiB，后续报告的 RSS 约 3.4–3.6 GiB，口径、负载和时段不同。两轮观察窗口都曾显示内存压力正常、没有交换；没有机身温度实测。遇到发热或卡顿，应分别采样基线、模拟器空闲、群语音、转写和退出后状态，记录同口径 CPU、内存压力、交换、时长及温度来源，别从瞬时 CPU 推出机身温度。

## App 的三类入口和收音模式

| 界面入口 | 行为与前提 |
| --- | --- |
| 开始测试 | 不向 Codex 提交。默认测试时长 60 秒；本地转写、本 App 内豆包听写均可用。手动豆包模式需要将听写结果「加入这一段」，用来对照识别 |
| 启动 | 主按钮。需选择「豆包输入法（自动）」，按「目标客户端」设置（默认按 BlueStacks 当前群名自动匹配 Codex 或 Antigravity）激活目标窗口并聚焦当前聊天输入框。无需输入聊天 ID；自动定位失败时可从日志页点「手动选择输入框」 |
| 软件辅助输入 | 用聊天 UUID 绑定目标，由 CLI 提交。可选离线 Faster Whisper small（CPU INT8、OpenCC 简体）或豆包自动转写。需核对 UUID，前台切换不会改变绑定目标 |

- 「启动」「软件辅助输入」互斥。选择其中一种时另一种禁用，包括选框、确认和启动过程；停掉当前监听再切换。App 管理辅助进程生命周期，日常不要再跑终端常驻监听。若提示已有监听，找到原会话正常停止，别删正在使用的锁文件或直接杀 PID 文件里可能过时的进程。项目未配置开机自启。
- 豆包普通自动模式先收音，再以 Fn 回放。默认停顿 1.8 秒，普通单段最长 12 秒。开启「60 秒长段录音」会从首个有效声音连续收 60 秒，然后分段回放；中途停顿继续录制。长段某片失败时保留已有文字，取消本轮自动发送。
- 豆包「免按实时上屏」只用于实时打字。共享回环选 BlackHole 2ch，独立通道选 BlackHole 16ch。开启实时上屏，免按快捷键设为「左 Option（Alt）+ 右 Shift」。启动先待命。独立模式可用按下、松开滴声提前启动和结束听写；共享回环使用有效音频触发。识别到结束词时以同一组合结束免按；未说结束词时静音默认 3 秒就退出听写，可调 1–15 秒，保留草稿并回到待命。单轮上限为 60 秒。免按与先录 60 秒再回放是两套路径。
- 结束词默认「完毕」，App 设置允许 2–12 个汉字。正常测试时优先单独说一遍；同一句尾部的行为应两种模式分别验收，实时打字按本轮新增文字的尾部检查，缓冲模式要求句末的结束词与正文有标点或空白边界。实时打字先核对同一输入框及新增范围，确认口令已删除后才按一次回车。
- 默认语音编辑口令是「删除{数字}个字」「删除上一段」「清空草稿」「撤销上一次」。编辑指令单独说，数字支持中文或阿拉伯数字，标点空格计入字数。撤销只恢复最近一次成功的语音编辑，要求当前草稿与操作后的状态相符；发送、续写等会使该撤销失效。原生输入框恢复失败时，日志区域可能显示「草稿已备份」及「复制草稿」，先取回全文再重试。
- 本地模型在本机离线推理。豆包听写可能在线处理音频；原始转写、群信息、账号和签名私钥不要纳入转交包。历史日志或报告对外转交前先检查并脱敏。

## 容易反复踩的坑

| 症状 | 已知原因与处理 |
| --- | --- |
| 启动时 Codex 输入框出现 `K` 或候选栏 | 早期带字母的免按组合未被输入法接管时，字母进入编辑器。现用两枚修饰键、区分左右，并只在对讲音频到来后触发。F19、右 Ctrl 和早期 K 组合都不是本机当前配置 |
| 切到了 Codex，但正文没进输入框，或停在 PTT 日志 | 到前台与文本框获得焦点是两步。检查当前聊天和输入框能否通过 macOS AX 确认；旧选中对象可能在切聊天、弹窗或窗口重建时失效。先确认目标再发键；识别不出时用手动选框兜底。避免用硬编码屏幕坐标或向未确认的窗口盲发按键 |
| 以前冒出 TextEdit 临时文稿、把字打到错误窗口 | 早期借 TextEdit 当外部听写结果容器，遇到焦点切换会打断使用。当前自动辅助模式使用 App 内听写，实时模式使用目标 Codex 编辑框。保留这两个输入目标的边界 |
| 识别出了「完毕」，仍未发出；旧版还出现过整句被清空 | 依次检查本轮新增文字、末尾匹配、输入框身份、选区/光标、删除后的完整正文和回车日志。保留逐步核对与草稿恢复，尤其别把全选回删作为结束词失败的恢复动作。正文中的叠字（如「测试测试」）应保留 |
| 只说很短的「完毕」没反应，或讲话开头少几个字 | 分开确认有没有过收音阈值、豆包是否已进入听写、最终转写是否真的是「完毕」。音频触发在声音到来后才发生，豆包首字还受启动和识别延迟影响。当前默认阈值 0.003；先拿相同样本比较音频帧和日志，再调阈值、有效语音长度或停顿设置。误识别先记实际文字，避免自动把相似读音当作发送口令 |
| 第一条出字，第二、三条很慢或没有字 | 区分未触发、豆包未退出、退出后迟到的文字、收尾错过下一段、回放延迟。免按退出后连续约 3 秒草稿仍未变化时才尝试补听；补听前再确认同一草稿。独立模式收尾和补听期间继续从 2ch 缓存，补听走 16ch；共享回环模式的回放仍可能漏新语音 |
| 不说「完毕」便没有消息，或隔一会儿发送得到空草稿 | 实时模式静音退出只结束听写，草稿留在 Codex。软件辅助模式的缓冲默认 45 秒，下一段到达时检查过期；长段路径至少给 180 秒续接间隔。先确认用的是哪种模式 |
| 日志写了 `queued`，又报已有 active writer 或恢复聊天失败 | CLI 接受队列与对话实际显示是两件事；查看目标聊天确认，避免重复入队。绑定模式要求本机桌面内置 CLI 与守护进程可用。CLI 路径在 Python 的 `CODEX`，旧脚本有默认目标 UUID，迁移时必须明确指定本次实际目标 |
| 辅助功能开关已经开启，App 却再次要求授权 | 先确认启动的是同路径新版和同一签名身份。重新用临时签名构建或切换证书会改变系统识别身份。权限不足时看 App 内提示，按需打开设置；日常启动时别反复弹系统设置。首次授权、身份变动或系统权限记录失效时由用户处理 |
| 点停止没反应，或下次显示已有监听 | 先看是否正等本次听写退出，并核对 App 管理的 Python 进程及采集子进程最终退出。Swift 会先取消正在操作输入框的任务、释放 Fn/免按，再结束 Python；不要另开一个监听掩盖旧进程。若要定位卡点，记录界面状态、进程树及日志末尾 |
| Electron 富文本输入框退格后只删一个字，或删字口令后下一句「完毕」无反应 | Chromium/Lexical 输入框退格后，界面与 `AXSelectedTextRange` 已更新，但 `AXValue` 缓存仍停留在退格前文本，导致逐字校验中断或下一次增量快照后缀错位。Antigravity 已通过 `AXStringForRange`、严格光标回退确认和 `staleAntigravityDraft` 映射修复（`cca6630`） |
| 目标 App（Electron）自动更新或冷启动后，连「手动选择输入框」也提示找不到编辑框 | Electron 渲染进程默认不展开 Web 辅助功能树，或更新后窗口焦点属性变化（如 Codex 26.1204.51411 / build 36969 出现 `窗口=1(focused=true), 焦点=nil`）。排查须在已授权的签名进程内探测 AX 树，未签名临时二进制会因 `AXIsProcessTrusted() == false` 读到 0 个窗口 |

## 构建、迁移和签名

App 必须留在项目根目录，运行时会从相邻的 `tools` 和 `.ptt-runtime` 找脚本、工具、模型及虚拟环境。整套日常启动不需要 ADB 读缓存；ADB 只为当前群名状态及旧实验使用。迁移重建 venv 和本机 Swift 工具，先检查目标 Mac 上的 BlueStacks、BlackHole、豆包输入法、桌面 Codex 及 Xcode 命令行工具。

以下依赖版本取自本机工作环境（Python 3.9.6）。依赖安装与首次模型下载需要联网。已有环境直接复用。

```sh
mkdir -p .ptt-runtime
python3 -m venv .ptt-runtime/venv
.ptt-runtime/venv/bin/python -m pip install \
  faster-whisper==1.1.1 ctranslate2==4.9.2 \
  opencc-python-reimplemented==0.1.7 numpy==2.0.2
HF_HUB_DISABLE_TELEMETRY=1 .ptt-runtime/venv/bin/python -c \
  'from faster_whisper.utils import download_model; download_model("small", output_dir=".ptt-runtime/model-small")'
xcrun swiftc -swift-version 5 tools/capture_blackhole.swift -o .ptt-runtime/capture_blackhole
xcrun swiftc -swift-version 5 tools/play_blackhole_sample.swift -o .ptt-runtime/play_blackhole_sample
./tools/build_ptt_settings.sh
codesign --verify --deep --strict --verbose=2 CommAgent.app
```

- App ID 为 `local.ptt.test-settings`，helper ID 为 `local.ptt.test-settings.doubao-hotkey`。这台 Mac 的构建脚本读取 `.ptt-runtime/signing-identity` 的证书指纹并使用登录钥匙串中的同一私钥；指纹文件本身不包含私钥。也支持显式指定 `PTT_SIGN_IDENTITY`。
- 如果构建停在 `codesign` 且出现 macOS 钥匙串授权弹窗，由用户允许签名工具使用既有私钥。一次最新构建在沙箱内校验报 `CSSMERR_TP_NOT_TRUSTED`，有登录钥匙串信任环境的校验通过。先区分信任环境与二进制损坏，别直接用临时签名重盖。
- 换机器需要目标机器上可用的签名身份和一次系统授权。使用用户已有的身份管理方法，保留辅助功能授权的正常流程；迁移包不复制钥匙串私钥。当前 App 的更新后签名已通过检查，跨安装和跨机器的授权延续要分别验证。代码更新沿用既有签名，钥匙串可能仍要求为本次构建允许 codesign。

## 验收清单、版本证据和下一步

- 已有现场证据：BlueStacks 收到并自动播放真实新群语音，BlackHole 有实测非静音；早期本地链路把实际语音送到过指定 Codex 聊天；用户在后续版本实际看到豆包直接在 Codex 输入框出字。短句误识别、豆包首次未落字、延时和可访问性定位都曾复现。
- 早期排队版本新增收尾语音排队、毫秒日志、撤销口令。模拟通过两条排队语音按序处理，覆盖上一条成功及需要补听两类情况，也测了 60 秒模拟缓存以及删除、删段、清空后的撤销与防覆盖。已做构建和签名校验。这条是早期版本证据，独立模式的后续实机状态见上文。
- 零音频回归先用下面的文字试运行，预期日志最终显示一次 `DRY RUN` 和原样「测试测试」。实际结束词、编辑框焦点、豆包以及键盘行为，应在专门测试聊天验证。
- 实机回归建议依次记录：启动后未收到语音时保持待命；三条短句含叠字，至少一条在上一段收尾时说；不说「完毕」走静音退出且保留草稿；单独与句末说「完毕」后核对实际只发一次；60 秒含停顿长语音；三种编辑和撤销；手动修改草稿后说撤销；停止后能重开；换输入框时保护原草稿；另用「软件辅助输入」验证 UUID。每轮用日志的检测、首次上屏、回放或补听、回车时间定位延迟，回车日志只代表按键动作。
- 独立模式已把新对讲音频和回放分到不同设备。还需在实机补听时发第二、第三段，验证缓存时间、顺序及重复写入保护。

```sh
printf '测试测试\n清空草稿\n撤销上一次。\n完毕\n' |
  ./tools/start_codex_voice.sh --transcript-stdin \
    --clear-phrase '清空草稿' --undo-phrase '撤销上一次'
```

## 历史资料索引

- [项目经验总结](LESSONS-LEARNED.md) · [下一阶段执行规划](PLAN-NEXT-PHASES.md)
- [模拟器安装、APK 核验、简中配置和资源短测](docs/archive/mac-ptt-verification-report.md)
- [ADB、音频采集、BlackHole、剪贴板、豆包及 CLI 的验证和失败证据](docs/archive/report-stage1-3.md)
- [安卓模拟器最初交接](docs/archive/HANDOFF-Mac-M4-Android-PTT-2026-12-07.md) · [ADB 与离线 STT 最初验收计划](docs/archive/HANDOFF-Mac-M4-ADB-STT-2026-12-09.md)
- [历史用户操作说明](USAGE-MAC.md)。遇到对实时打字快捷指令或后台监听方式的旧描述，以本交接及现行源码为准。

## Git 版本恢复

首个基线标签为 `v0.1.0`。日常改动完成验证后按功能或修复提交；需要留存的稳定版本使用带说明的标签。本地仓库中的提交和标签记录源码、脚本与文档。运行目录、编译产物、钥匙串、App 偏好设置、模拟器登录及音频路由仍属于本机环境。

```sh
git tag --list
git log --oneline --decorate
git show v0.1.0
```

要回到某一版本继续修改，先确认当前改动已妥善保存，再从对应标签建分支。以下用基线举例。

```sh
git status --short
git switch -c restore-v0.1.0 v0.1.0
./tools/build_ptt_settings.sh
```

当前 Git 仓库是本地仓库。另有未发布的脱敏源码草案，放在被 Git 忽略的 .ptt-runtime/open-source/duijiangji；它比当前运行分支旧，公开前仍需确认发布许可证及账号。原始版本历史不要直接发布。

App 运行时会读取当前项目目录里的脚本。切换用于运行的版本前先停止监听并退出 App；重新构建后再打开。要恢复到开发主线，保存恢复分支的改动后执行 `git switch main` 并重建 App。也可以只检出旧版本到临时工作树检查，保留当前运行目录。
