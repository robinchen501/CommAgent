# Mac 对讲机语音输入 Codex · 项目维护交接

更新于 2026-12-09（PST）。这是整套项目的接手入口，覆盖设备与模拟器、曾试过的取音路线、转写与发消息、PTT App、构建签名，以及已踩过的坑。历史报告保留每轮实验的原始边界。

## 接手先做什么

1. 打开项目根目录的「PTT 对讲机测试.app」。如更新时旧 App 正在运行，退出后从同一路径重开。确认 BlueStacks Air 正在运行、官方小米对讲机已进入用户指定的测试群、收到的新语音会自动播放。
2. 在「连接与音频」检查 BlueStacks、BlackHole 音频路由和「当前通道」。先跑「开始测试」，说一段无副作用的文字，再单独说「完毕」，看日志里的草稿和 `DRY RUN`。开始测试前先停现有 App 或终端监听。
3. 主要使用路径是豆包自动模式下的「启动」：在 Codex 打开目标聊天，回到 PTT App 点「启动」。App 切回 Codex 并定位输入框，收到对讲语音后豆包直接落字。用测试聊天验证草稿、快捷口令和回车。要用聊天 ID 提交时，改用「软件辅助输入」并在确认框核对目标。

## 架构与交付内容

```text
实体对讲机 → 小米对讲机群 → BlueStacks Air 内官方 Android App 自动播放
                                       ↓
                          macOS BlackHole 2ch 虚拟回环
                                       ↓
           PTT App 管理 Python 监听会话和 Core Audio 采集进程
                         ↙                           ↘
    豆包直接在已确认的 Codex 输入框听写       本地 Whisper 或豆包自动回放转写
    读回文本，处理口令并按回车                拼接草稿，按实际聊天 UUID 交给 CLI
```

| 入口 | 维护内容 |
| --- | --- |
| [tools/PTTSettings.swift](tools/PTTSettings.swift) | SwiftUI、设置、模式互锁、BlueStacks 与音频状态、会话和日志、输入框定位、豆包按键、草稿核对和恢复 |
| [tools/start_codex_voice.sh](tools/start_codex_voice.sh) / [tools/ptt_to_codex.py](tools/ptt_to_codex.py) | 使用项目 venv，管理监听独占锁、采集、切段、免按收尾队列、本地模型和 CLI 提交 |
| [tools/ptt_command_buffer.py](tools/ptt_command_buffer.py) | 结束词、草稿缓冲、中文与阿拉伯数字口令解析。原生输入方式也用它分类，实际编辑由 Swift 完成 |
| [tools/ptt_doubao.py](tools/ptt_doubao.py) / [tools/doubao_hotkey.swift](tools/doubao_hotkey.swift) | 豆包预检、音频回放、辅助功能和按键探测，App 随包签名 helper |
| [tools/capture_blackhole.swift](tools/capture_blackhole.swift) / [tools/play_blackhole_sample.swift](tools/play_blackhole_sample.swift) | 48 kHz、双声道、Float32 PCM。20 ms 一帧，合计 384,000 字节/秒 |
| [tools/ptt_group_channel.py](tools/ptt_group_channel.py) | 通过 BlueStacks 的 `hd-adb` 和 UI 布局读当前群名 |
| [tools/build_ptt_settings.sh](tools/build_ptt_settings.sh) | 构建 App 与 helper，沿用签名、校验后复制到项目根目录 |
| [tools/ptt_listener.py](tools/ptt_listener.py)、[tools/capture_bluestacks_audio.swift](tools/capture_bluestacks_audio.swift)、[tools/capture_process_tap.swift](tools/capture_process_tap.swift) | 历史 ADB 缓存、ScreenCaptureKit、Core Audio 进程 Tap 实验，供研究 |

## 模拟器、项目边界和取音经验

- 已测环境为 Apple Silicon Mac mini M4、24 GB、macOS 27.2.1（26B131）、BlueStacks Air 5.21.795.7549、官方小米对讲机 2.24.20（`com.ifengyu.intercom`）。模拟器安装和 APK 签名证据在历史报告里。登录、验证码和 macOS 授权由用户处理。Android 首选语言已按用户要求设为简体中文。实体对讲机的蓝牙直连或透传未验收。
- 先验证小米群收到语音，再验证自动播放，最后验证 BlackHole 确实得到非静音帧。这三步各有独立故障。默认媒体输出和系统提示音输出设为 BlackHole 2ch；豆包自动模式还要求系统默认输入及豆包麦克风都选 BlackHole 2ch，且 macOS 当前输入源为豆包。暂停其他会向相同音频设备发声的 App，测试完按用户需要恢复原路由。
- 「当前通道」是群名状态显示。只读查询要求本机只有一个可用的 BlueStacks 模拟器设备，并停在小米群聊页面；读不到时在群页面点「刷新通道」。当前群名既不能证明有声音，也不会过滤回环音频。PTT App 可以显示模拟器运行状态、检查音频及打开声音设置。模拟器 CPU、内存、帧率、群切换和应用内功能目前仍由模拟器操作。
- ADB 普通 shell 曾读到一条公开缓存并完成解码转写。随后新到的三条语音在界面可见、能点播，外部 `cache/speech` 仍无新增。私有目录权限不足。网关连通性曾异常，但可正常点播的证据不足以把缓存行为归因于网关。继续排查时别把「ADB 连上」或「旧文件可读」当作增量监听成功。
- ScreenCaptureKit 应用过滤试录近静音，试过 BlueStacks 进程 Tap，设备启动后仍有零回调的实测。BlackHole 路线后来验证了实际群语音和自动播放，并成为当前运行依赖。共用回环的代价是音频没有进程、群、发言者身份；群名展示无法补上这项信息。
- 资源数据只做过短测。初轮报告的进程 MEM 约 8.5 GiB，后续报告的 RSS 约 3.4–3.6 GiB，口径、负载和时段不同。两轮观察窗口都曾显示内存压力正常、没有交换；没有机身温度实测。遇到发热或卡顿，应分别采样基线、模拟器空闲、群语音、转写和退出后状态，记录同口径 CPU、内存压力、交换、时长及温度来源，别从瞬时 CPU 推出机身温度。

## App 的三类入口和收音模式

| 界面入口 | 行为与前提 |
| --- | --- |
| 开始测试 | 不向 Codex 提交。默认测试时长 60 秒；本地转写、本 App 内豆包听写均可用。手动豆包模式需要将听写结果「加入这一段」，用来对照识别 |
| 启动 | 主按钮。需选择「豆包输入法（自动）」，尝试自动激活 Codex 并聚焦当前聊天输入框。无需输入聊天 ID；自动定位失败时可从日志页点「手动选择输入框」 |
| 软件辅助输入 | 用聊天 UUID 绑定目标，由 CLI 提交。可选离线 Faster Whisper small（CPU INT8、OpenCC 简体）或豆包自动转写。需核对 UUID，前台切换不会改变绑定目标 |

- 「启动」「软件辅助输入」互斥。选择其中一种时另一种禁用，包括选框、确认和启动过程；停掉当前监听再切换。App 管理辅助进程生命周期，日常不要再跑终端常驻监听。若提示已有监听，找到原会话正常停止，别删正在使用的锁文件或直接杀 PID 文件里可能过时的进程。项目未配置开机自启。
- 豆包普通自动模式先收音，再以 Fn 回放。默认停顿 1.8 秒，普通单段最长 12 秒。开启「60 秒长段录音」会从首个有效声音连续收 60 秒，然后分段回放；中途停顿继续录制。长段某片失败时保留已有文字，取消本轮自动发送。
- 豆包「免按实时上屏」只用于实时打字。豆包麦克风选 BlackHole 2ch，开启实时上屏，免按快捷键设为「左 Option（Alt）+ 右 Shift」。启动只待命，收到 BlackHole 的有效音频才触发，检测的是声音阈值。识别到结束词时以同一组合结束免按；未说结束词时静音默认 3 秒就退出听写，可调 1–15 秒，保留草稿并回到待命。单轮上限为 60 秒。免按与先录 60 秒再回放是两套路径。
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
| 第一条出字，第二、三条很慢或没有字 | 区分未触发、豆包未退出、退出后迟到的文字、收尾错过下一段、回放延迟。免按退出后连续约 3 秒草稿仍未变化时才尝试补听；补听前再确认同一草稿。当前版本收尾等待确认时把新音频缓存，按收到顺序处理；补听或回放实际占用同一 BlackHole 时仍可能漏掉新语音 |
| 不说「完毕」便没有消息，或隔一会儿发送得到空草稿 | 实时模式静音退出只结束听写，草稿留在 Codex。软件辅助模式的缓冲默认 45 秒，下一段到达时检查过期；长段路径至少给 180 秒续接间隔。先确认用的是哪种模式 |
| 日志写了 `queued`，又报已有 active writer 或恢复聊天失败 | CLI 接受队列与对话实际显示是两件事；查看目标聊天确认，避免重复入队。绑定模式要求本机桌面内置 CLI 与守护进程可用。CLI 路径在 Python 的 `CODEX`，旧脚本有默认目标 UUID，迁移时必须明确指定本次实际目标 |
| 辅助功能开关已经开启，App 却再次要求授权 | 先确认启动的是同路径新版和同一签名身份。重新用临时签名构建或切换证书会改变系统识别身份。权限不足时看 App 内提示，按需打开设置；日常启动时别反复弹系统设置。首次授权、身份变动或系统权限记录失效时由用户处理 |
| 点停止没反应，或下次显示已有监听 | 先看是否正等本次听写退出，并核对 App 管理的 Python 进程及采集子进程最终退出。Swift 会先取消正在操作输入框的任务、释放 Fn/免按，再结束 Python；不要另开一个监听掩盖旧进程。若要定位卡点，记录界面状态、进程树及日志末尾 |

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
codesign --verify --deep --strict --verbose=2 'PTT 对讲机测试.app'
```

- App ID 为 `local.ptt.test-settings`，helper ID 为 `local.ptt.test-settings.doubao-hotkey`。这台 Mac 的构建脚本读取 `.ptt-runtime/signing-identity` 的证书指纹并使用登录钥匙串中的同一私钥；指纹文件本身不包含私钥。也支持显式指定 `PTT_SIGN_IDENTITY`。
- 如果构建停在 `codesign` 且出现 macOS 钥匙串授权弹窗，由用户允许签名工具使用既有私钥。一次最新构建在沙箱内校验报 `CSSMERR_TP_NOT_TRUSTED`，有登录钥匙串信任环境的校验通过。先区分信任环境与二进制损坏，别直接用临时签名重盖。
- 换机器需要目标机器上可用的签名身份和一次系统授权。使用用户已有的身份管理方法，保留辅助功能授权的正常流程；迁移包不复制钥匙串私钥。当前 App 的更新后签名已通过检查，跨安装和跨机器的授权延续要分别验证。

## 验收清单、版本证据和下一步

- 已有现场证据：BlueStacks 收到并自动播放真实新群语音，BlackHole 有实测非静音；早期本地链路把实际语音送到过指定 Codex 聊天；用户在后续版本实际看到豆包直接在 Codex 输入框出字。短句误识别、豆包首次未落字、延时和可访问性定位都曾复现。
- 2026-12-09 最新构建新增收尾语音排队、毫秒日志、撤销口令。模拟通过两条排队语音按序处理，覆盖上一条成功及需要补听两类情况，也测了 60 秒模拟缓存以及删除、删段、清空后的撤销与防覆盖。已做构建和签名校验。当前这次改动尚无真实对讲机 → 豆包 → Codex 的完整验收。
- 零音频回归先用下面的文字试运行，预期日志最终显示一次 `DRY RUN` 和原样「测试测试」。实际结束词、编辑框焦点、豆包以及键盘行为，应在专门测试聊天验证。
- 实机回归建议依次记录：启动后未收到语音时保持待命；三条短句含叠字，至少一条在上一段收尾时说；不说「完毕」走静音退出且保留草稿；单独与句末说「完毕」后核对实际只发一次；60 秒含停顿长语音；三种编辑和撤销；手动修改草稿后说撤销；停止后能重开；换输入框时保护原草稿；另用「软件辅助输入」验证 UUID。每轮用日志的检测、首次上屏、回放或补听、回车时间定位延迟，回车日志只代表按键动作。
- 若要解决回放期间也能无损接收，先确认能将新对讲音频与回放隔离，避免持续监听时把自身回放当成下一条。已有进程采集实验结果见下方。若只追求少等和稳定，应先以真实连续语音复测现有队列，避免同时重写两套输入路径。

```sh
printf '测试测试\n清空草稿\n撤销上一次。\n完毕\n' |
  ./tools/start_codex_voice.sh --transcript-stdin \
    --clear-phrase '清空草稿' --undo-phrase '撤销上一次'
```

## 历史资料索引

- [模拟器安装、APK 核验、简中配置和资源短测](mac-ptt-verification/report.md)
- [ADB、音频采集、BlackHole、剪贴板、豆包及 CLI 的验证和失败证据](report-stage1-3.md)
- [安卓模拟器最初交接](HANDOFF-Mac-M4-Android-PTT-2026-12-07.md) · [ADB 与离线 STT 最初验收计划](HANDOFF-Mac-M4-ADB-STT-2026-12-09.md)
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

App 运行时会读取当前项目目录里的脚本。切换用于运行的版本前先停止监听并退出 App；重新构建后再打开。要恢复到开发主线，保存恢复分支的改动后执行 `git switch main` 并重建 App。也可以只检出旧版本到临时工作树检查，保留当前运行目录。
