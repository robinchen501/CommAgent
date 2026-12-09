# Mac M4 ADB 离线转写验证报告

## 阶段 1 · 技术验证完成，用户回复继续

- **ADB**：BlueStacks Air 5.21.795.7549，内置 `hd-adb` 35.0.1。用户处理开关后，`127.0.0.1:5555` 的 shell 成功恢复。使用独立 ADB 服务端口 5038，命令完成后关闭。执行身份为 UID 2000（shell），无需 Root。
- **缓存**：`/sdcard/Android/data/com.ifengyu.intercom/cache/speech/`。目录权限 2770，所属组 `ext_data_rw`，ADB shell 在该组内。当前只看到一条无扩展名的长数字文件 `1978964284312272757`，权限 0660，4329 字节，模拟器文件时间 2026-12-08 14:14:53 PST。该样本与上一轮约 4 秒语音的时间和长度吻合，ID 与交接里的 Windows 旧缓存不同。SHA-256 为 `cf142e7b9a023a08027b8b9dfdd7b4aeb4ceb30786228e942194097c3cae835a`。
- **解码**：原始缓存只读拉取，本地副本补 `#!AMR\n`。内置 FFmpeg 的原生 AMR 解码器丢掉部分 DTX 帧，AudioToolbox 解码器无法初始化。改用 OpenCORE AMR-NB 0.1.6 解码完整 198 帧，再用 FFmpeg 转成 16 kHz 单声道 16-bit PCM WAV。3.96 秒，平均 −41.3 dBFS，峰值 −21.8 dBFS。
- **离线简体转写**：Faster Whisper 1.1.1，预下载的 Systran `small` 模型，CPU INT8，`zh`，简体提示，beam 5，关闭 VAD 和前文条件，OpenCC `t2s`。仅加载本地模型，设置离线环境变量。模型加载 0.480 秒，推理 1.383 秒。原始与简体文本一致，均为「测试测试测试」。特征计算曾警告，复核音频样本和特征值均为有限值。

[ADB 连接](evidence-stage1/adb-after-user-toggle.txt) · [缓存属性](evidence-stage1/cache-stat.txt) · [SHA-256](evidence-stage1/cache-sha256.txt) · [解码日志](evidence-stage1/decode-opencore.txt) · [电平](evidence-stage1/levels-opencore.txt) · [转写](evidence-stage1/transcript.json) · [特征检查](evidence-stage1/feature-check.txt)

## 阶段 2 · 阻断，已停止

收到用户「继续」，按阶段 1 结果确认继续执行。已实现本地模型单次加载、旧缓存基线、按文件名去重、文件大小稳定后只读拉取、离线简体转写、剪贴板写入及回读、提示音、有界 ADB 重连与退出收尾。脚本语法检查通过。剪贴板分支尚无真实样本覆盖。

监听 18:33:57 就绪，记录到 1 个基线文件。用户报告按顺序说了「测试1」「测试2」「测试3」。18:36 在 BlueStacks 的 codex 群现场确认三条来自对讲机的新语音消息，每条显示 3 秒。同时 ADB 只读检查 `cache/speech`，目录仍只有原始的基线文件，未见新增语音文件。没有触发旧语音转写。

| 用户原话 | 群内收到 | 新增缓存 | 剪贴板 | 松手到上板 |
| --- | --- | --- | --- | --- |
| 测试1 | 是 | 未观察到 | 未写入 | 无数据 |
| 测试2 | 是 | 未观察到 | 未写入 | 无数据 |
| 测试3 | 是 | 未观察到 | 未写入 | 无数据 |

资源采样期间监听器 CPU 0–3.1%，RSS 约 407 MiB；BlueStacks CPU 0.5–147.4%（多核口径），RSS 约 3.38–3.51 GiB；内存压力正常（1），交换 0 MB。上述指标仅覆盖等待和收到语音时的资源，未覆盖转写负载。

18:36:45 已用 Ctrl+C 结束监听，临时 ADB 服务随脚本退出，资源采样随后停止。BlueStacks 保留当前群会话。尚未验证点播是否会触发下载并生成语音缓存，因此不能将其视为已证实的原因。

[脚本](tools/ptt_listener.py) · [启动入口](tools/start_ptt.sh) · [运行日志](evidence-stage2/run.txt) · [收音与缓存对照](evidence-stage2/receive-check.txt) · [资源采样](evidence-stage2/resources.txt)

## 阶段 3 · 未启动

阶段 2 未通过，未启用自动粘贴，也未请求辅助功能权限。上一轮报告和证据未覆盖。本轮没有发群消息、修改或删除 App 缓存、连接蓝牙、录制麦克风或上传语音。

## 阶段 2 · 追加排查

正常点播第一条新语音后，再查 `cache/speech`，仍只有基线文件。外部应用目录复查未发现其他新增语音文件。ADB shell 对内部 `/data/data/com.ifengyu.intercom/cache` 返回 Permission denied。未提权。

App 日志在该测试窗口里两次记录 `CacheManager.updateMyself` 连不上 `gateway2.cmpoctob2.cn:443` 的 IPv6 地址。随后在 Mac 上对同一主机做公开 HTTPS 连通测试，IPv4/IPv6 直连均超时，现有 v2rayN 代理也未完成 TLS 连接。这证实观察到一个服务网关不可达，尚无证据表明它就是语音内容的下载入口。建议用不同的可信网络复测一条已收语音，再决定是否重跑三条验收。未改变网络配置，临时 ADB 服务已关闭。

[点播后目录](evidence-stage2/after-first-replay.txt) · [目录权限](evidence-stage2/cache-path-recheck.txt) · [网关连通测试](evidence-stage2/gateway-connectivity.txt)

用户确认 Mac 实际听到了点播语音，已核实至少一条新语音的回放出声。故不能将前述网关异常归因为该语音无法加载。APK 清单未声明 `debuggable`；普通 ADB 仍无法读取应用私有目录。没有证据确认音频位于私有文件、内存或其他位置。其他音频采集路线未启动，等待用户明确授权。

### 阶段 2 · BlueStacks 播放输出替代路线

用户授权后，先用已有的「测试1」做本机短时验证。ScreenCaptureKit 使用 BlueStacks 应用过滤器，仅订阅系统音频输出，显式关闭麦克风。两次试录输出均为静音，峰值 −91 dBFS，未送入转写或写剪贴板。

随后实现 Core Audio 私有进程 Tap，只选 BlueStacks PID，播放保持开启，未选任何麦克风或物理输入。Tap 和私有聚合设备已创建，但音频设备启动未返回、未采到音频帧，已终止该试录进程。权限状态待用户手动确认。阶段 2 三条新语音验收仍未通过。

[ScreenCaptureKit 探测](evidence-stage2/output-audio/permission-probe.txt) · [Core Audio 试录工具](tools/capture_process_tap.swift)

权限处理后复测，Core Audio 已能启动专属 Tap（BlueStacks PID 17480，48 kHz 双声道）。两次带计数的限时回放复测均为 0 次设备输入回调、0 字节、0 帧。第二次使用系统查询到的已注册 Tap UID，并内嵌系统音频用途说明，结果相同。至此确认当前私有 Tap 虽能启动，但没有向本机采集程序交付音频。未运行转写、未写入剪贴板、未启动后续监听。所有试录已退出，BlueStacks 群页面保留。阶段 2 仍阻断。

[复测日志](evidence-stage2/output-audio/test-tap-io.txt) · [实际 Tap UID 复测](evidence-stage2/output-audio/test-tap-uid.txt)

后续复测用当前无物理输入流的播放设备为 Core Audio 私有聚合设备提供时钟。Tap 能启动，但仍为 0 次输入回调。另完成一次 ScreenCaptureKit 限时人工对照窗口，文件峰值 −91 dBFS，测试窗口内是否确有人工点播尚无确认。BlueStacks Air 5.21.795.7549 的设置分类、偏好设置和音量菜单中未见独立扬声器设备选择，音量菜单显示麦克风关闭。未修改默认输出或驱动，限时测试均已退出。下一可测试路线需要批准安装虚拟回环驱动及临时调节输出范围。

[播放时钟复测](evidence-stage2/output-audio/test-tap-clock.txt) · [人工对照窗口](evidence-stage2/output-audio/manual-control.txt)

重启后只读确认 BlackHole 2ch 0.7.1 已安装并加载，Core Audio 报告虚拟设备具备双声道输入和输出。当前媒体和系统提示音仍指向 HUAWEI AM08。用户要求环境安静，任何外放需另行明确许可。本轮未播放、录音或切换输出。后续无声试录须先核对输出确已指向 BlackHole 2ch，并禁用测试提示音。

已完成 BlackHole 2ch 无声自测。通过 Core Audio 直接向经设备名和虚拟传输类型双重确认的 BlackHole 2ch 写入合成 PCM，直接从同一虚拟设备读回。收到 57 次回调，读回峰值 0.02，与写入幅度一致。未切换默认输出，媒体和提示音路由仍为 HUAWEI AM08。未向物理设备播放或采集。此项只验证虚拟回环，当前会话的模拟器界面控制不可用，未进行群语音点播或端到端验证。

[无声回环日志](evidence-stage2/output-audio/blackhole-silent-loopback.txt)

### BlackHole 真实群语音取音

通过 ADB 确认当前在 codex 群，确认媒体和系统提示音均路由到 BlackHole 2ch，再用 ADB 点播旧的 4 秒基准语音及「测试1」。录音工具仅打开 BlackHole 虚拟设备，未使用麦克风或物理输出。两段均收到非静音 PCM，峰值分别为 −21.8、−9.6 dBFS。离线 small 模型分别输出「尝试尝试尝试」和「测试音，」，与已知原话「测试测试测试」「测试1」不完全一致。两段增益对照仍未校正误识别。此项确认取音链路可用；现场三条接收自动分段、转写准确度、剪贴板与延迟仍未验收。试录和临时 ADB 服务均已结束；为保持现场安静，默认输出暂留 BlackHole 2ch，未恢复到 HUAWEI AM08。

[测试1 取音日志](evidence-stage2/output-audio/blackhole-test1.txt) · [测试1 转写结果](evidence-stage2/output-audio/blackhole-test1-transcript.json)

### 豆包输入法合成样本对照

本机豆包输入法 macOS 1.1.2。确认默认输入、媒体及提示音均指向 BlackHole 2ch，用户在空白文本框开启听写后，测试工具仅向 BlackHole 送入合成普通话「测试一、测试二、测试三」。发送字节数 1,037,240，与样本一致。用户截图中的落字为「测试一、测试二、测试三。」三项内容与顺序均正确。未使用真实群语音、实体麦克风或外放。未断网，也未观察到离线模式证据，因此回环听写准确性已确认，离线属性、无人值守接收和连续三条自动入剪贴板仍未验收。默认输入暂留 BlackHole，原输入为 MiRemoteV 2ch；默认输出为 BlackHole，原输出为 HUAWEI AM08，避免在现场恢复外放。

[送音日志](evidence-stage2/output-audio/doubao-synthetic-injection.txt)

### 豆包听写自动触发

为验证无人手按的语音入口，编写了受目标应用焦点检查约束的 macOS 快捷键工具，支持配置 Fn、左 Option 或右 Option，以及单次或双次触发。工具编译成功；系统权限预检返回 `Accessibility trusted: false`。已触发系统授权请求，等待用户手动处理。当前未发任何合成按键，未启动真实群语音识别或剪贴板写入。语音分段和自动读回文字尚未验收。

辅助功能授权后预检通过。Fn、左右 Option 的单击或双击未产生文字；在指定空白 TextEdit 文稿自动长按 Fn，向 BlackHole 送入合成语音，自动松键后从辅助功能接口读回「测试一、测试二、测试三。」。随后以独立空白文稿用脚本从头重跑，成功写入 macOS 剪贴板并回读一致。没有人工按键、外放、实体麦克风或真实群语音上传。已获准仅对下一次专门发送的三条测试群语音使用豆包云端识别。真实消息接收自动分段、三条端到端验收及延迟仍待测。

[自动转写脚本](tools/transcribe_doubao_sample.sh) · [自动剪贴板验收](evidence-stage2/output-audio/doubao-auto-clipboard.txt)

### 三条新群语音的 BlackHole 和豆包剪贴板验收

限时采集 95 秒，仅使用 BlackHole 虚拟输入和输出，三条新群语音在接收时自动出现在回环里，无需手动点播。检测到 4 个区段，最早的一段短声未授权，经本地对照排除。用户确认后三条测试原话，其本地转写与顺序足以校对段落归属，只有这三条经授权送入豆包。豆包分别输出「第一条，今天晴天。」「第二条，打开窗口。」「第3条测试结束。」，三次写入剪贴板后回读均一致，第三条有数字和标点格式差异。第一和第三条首次未落字，各限一次重试后成功，未重复写剪贴板。第二条成功尝试的处理耗时 7 秒，其他成功尝试约 7 秒（工具实际运行时间，非松手到上板）。本轮先完成整段采集、人工确认归属，再逐条转写，因此未达到实时、无人值守且连续首跑通过的门槛。

一次首次失败阶段的 14 个资源样本里，豆包 CPU 0–1.5%、RSS 约 215 MiB，BlueStacks CPU 0.4–2.9%、RSS 约 3.60 GiB，系统内存压力等级 1，交换 0 MB。该资源窗口不能代表三次成功识别负载。采集、转写进程均已结束，未启用阶段 3；默认输入及媒体、提示音仍保持 BlackHole 以维持安静。

[第一条](evidence-stage2/output-audio/doubao-live-result-1-retry.txt) · [第二条](evidence-stage2/output-audio/doubao-live-result-2.txt) · [第三条](evidence-stage2/output-audio/doubao-live-result-3-retry.txt) · [资源抽样](evidence-stage2/output-audio/doubao-live-resources.txt)

### 无人值守指令模式

用户后续要求绑定本机 Vibe Coding 输入窗口，累计 PTT 转写并在自定义结束语「完毕」后自动点击发送。已实现并验证结束词和指令缓冲的本地逻辑，支持单独一条「完毕」或明确分隔的句尾结束词，忽略正文中的结束词、空指令和重复结束词。尚待用户指定唯一发送窗口，并确认 PTT 通道的发言者范围。没有启用常驻监听或自动发送。

### 实时 PTT 到当前 Codex 聊天

用户确认专用 codex 群只有自己的授权设备发送，目标绑定当前聊天「验证 BlueStacks Air 群语音与资源占用」。已实现 BlackHole 连续流、音频分段、Whisper 本地识别、可配置结束词和 Codex 官方 CLI 队列提交。默认试运行，显式 `--send` 才发送；目标绑定聊天 ID，无需聚焦编辑器。合成试运行只匹配一次。真实单次测试识别为「请回复收到,完毕。」，移除结束语后约 1.39 秒内把「请回复收到」交给 Codex CLI 队列。CLI 提示当时本机守护进程未启动，未能恢复聊天。之后启动了随桌面安装的本机守护进程，未启用远程控制；本机协议连接两次初始化超时，当前聊天历史暂未确认该消息出现。已停止测试监听，没有重复入队。发送实现现增加守护进程预检，并将无法恢复时明确报为仅入队。未部署开机启动。所有语音推理在本机，测试未使用实体麦克风或外放。

[启动脚本](tools/start_codex_voice.sh) · [使用说明](USAGE-MAC.md) · [真实测试日志](evidence-stage2/output-audio/codex-voice-one-shot.txt)
