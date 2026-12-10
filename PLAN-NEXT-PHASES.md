# Mac PTT 对讲机 · 下一阶段执行规划

更新于 2026-12-10（PST）。本文档面向接手开发的 Agent，给出**已由用户拍板确认**的路线、红线约束、分阶段任务拆解、涉及文件、验收标准和止损边界。项目现状、环境配置与历史坑点见 [项目维护交接](HANDOFF-PTT-CODEX-MAC.md)。

---

## 一、用户拍板的硬性约束（不可违背）

1. **必须在目标 App 各自界面逐字上屏**：继续保留豆包输入法在 Codex、Antigravity 各自聊天输入框内实时听写、回读、删结束词并按回车发送的路线；**不要**改成「PTT App 内集中写草稿再调 CLI / HTTP API 发送」。
2. **保持「一目标一群」+ BlueStacks 自动跟随（方案 B）**：Codex 与 Antigravity 各自独立建群（目前群名为 `codex` 与 `Antigravity`），不合并为单群口令切换。
3. **转写引擎固定为豆包输入法**：正常实时听写、排队回放和补听均使用豆包，不要改用本地 Faster Whisper 替代主路径。
4. **安全与签名红线**：
   - 严禁硬编码屏幕坐标盲点，严禁向未确认身份的窗口/输入框盲发按键；
   - 严禁把「全选 + 回删」作为结束词或快捷指令失败后的恢复动作；
   - 重新构建 `PTT 对讲机测试.app` 时必须沿用 `.ptt-runtime/signing-identity` 中的既有签名身份（见 `tools/build_ptt_settings.sh`），不得用临时签名覆盖导致辅助功能授权失效；
   - 更改 macOS 系统偏好或目标 App 自动更新设置前，先征得用户同意；
   - 每完成一个独立阶段并实机验证通过后做一次本地 Git 提交（仅含源码与文档，不提交音频、运行目录或 App 产物）；全部关键验收通过后再打 `v0.2.0` 标签。

---

## 二、当前阻塞基线（接手起点）

- **当前 `HEAD`**：见 `git log -n 5 --oneline`（`d323db7` 为 Antigravity 实测通过基线，`7faf049` 起包含待验证的 Codex Web 辅助功能唤醒与诊断日志）。
- **已验证可用**：BlueStacks `Antigravity` 群 → 按群名自动匹配 Antigravity（`com.google.antigravity`）→ 新版 5 ms 步进 40/60 ms 双滑动窗滴声检测（按下/松开均命中）→ 豆包实时上屏 → 删「完毕」并回车发送。
- **当前阻塞（必须先解）**：`ChatGPT.app`（Bundle ID `com.openai.codex`，版本 `26.1204.51411`，build `36969`，使用 `Codex Framework.framework`）在 2026-12-10 01:19 被 Sparkle 自动更新重启后，PTT App 无论是「启动」自动定位还是「手动选择输入框」均无法定位到输入框。最新日志诊断：
  ```text
  Codex 已在前台 · 未确认聊天输入框（前台=ChatGPT(com.openai.codex), 窗口=1(focused=true), 焦点=nil）
  ```
  即便已在 `PTTSettings.swift` 对 `com.openai.codex` 设置 `AXManualAccessibility = true` 和 `AXEnhancedUserInterface = true`，`kAXFocusedUIElementAttribute` 仍返回 `nil`。

---

## 三、分阶段执行计划

### 阶段 0：止血，恢复 Codex 回归（最高优先级，阻塞项）

**目标**：恢复 Codex 群的自动定位、实时上屏、「完毕」发送与语音编辑口令，且不破坏 Antigravity 群。

**涉及文件**：
- [tools/PTTSettings.swift](tools/PTTSettings.swift)（`TypingApp`、`TypingTarget`、`locateComposer`、`selectedField`、`isFocused`、`removeEnding`）
- [tools/build_ptt_settings.sh](tools/build_ptt_settings.sh)

**执行步骤**：
1. **核对授权与进程状态**：
   - 确认系统设置「隐私与安全性 → 辅助功能」中「PTT 对讲机测试」开关有效，且运行的是项目根目录最新签名构建（`codesign --verify --deep --strict --verbose=2 'PTT 对讲机测试.app'`）。
   - 确认 Antigravity 群在当前版本仍能正常进入 `READY`（用来交叉判断是 PTT App 自身 AX 权限失效，还是仅 Codex 36969 的 AX 行为变化）。
2. **用有授权的进程探测新版 Codex 窗口 AX 树**：
   - 注意：独立未签名命令行工具（如临时 `swiftc` 产物）在 macOS 上 `AXIsProcessTrusted() == false`，读不到窗口树；必须在已签名的 `PTT 对讲机测试.app` 内（或随包签名 helper）输出 Codex 窗口 AX 节点摘要。
   - 重点排查 4 件事：
     1. `ChatGPT.app` 36969 窗口内是否仍暴露 `AXWebArea` / `AXTextArea` / `AXTextField`，还是改为了 `AXGroup` + `contenteditable` 或其他 `AXRole`；
     2. 为什么 `kAXFocusedWindowAttribute` 有值（`focused=true`）而 `kAXFocusedUIElementAttribute` 为 `nil`（是否焦点落在了子进程 / 独立 Helper PID，或者只有鼠标点中后特定属性才非空）；
     3. 输入框 placeholder / description / identifier 文案是否变化（旧匹配：`prompt-textarea`、`chat-composer`、`message-input`、`和 codex 一起工作`、`work with codex`、`ask codex`）；
     4. 如果点中输入框后 `AXValue` / `AXSelectedTextRange` 行为与 Antigravity 类似（退格缓存滞后），评估是否复用 `liveText` + 光标回退确认逻辑。
3. **固定 Codex 版本 / 关闭后台静默更新**（需先征得用户同意）：
   - 检查 Sparkle 自动更新偏好或记录稳定版本备份路径，防止验收中途再次被后台静默升级。
4. **修复并重签构建**：
   - 修改 `tools/PTTSettings.swift`，执行 `./tools/build_ptt_settings.sh` 与 `codesign --verify --deep --strict --verbose=2 'PTT 对讲机测试.app'`，退出旧 App 并启动新版。

**验收标准（DoD）**：
- BlueStacks 切到 `codex` 群，点「启动」→ 日志打印 `已按当前群名「codex」匹配目标：Codex` 与 `READY`；
- 实体 PTT 在 Codex 群完成 1 轮完整回归：按下滴声唤醒、松开滴声结束、文字准确进入 Codex 输入框、删字/清空/撤销口令正常、说「完毕」删口令并仅发送一次；
- 切回 `Antigravity` 群复测 1 轮，确认无回归；
- 完成后提交本阶段源码。

**止损条件**：
- 若证实 Codex 36969 彻底移除了原生 AX 文本属性且无安全回读通道，停下来向用户汇报证据，提供「回退 Codex 旧版」或「Codex 临时切软件辅助输入（CLI）」选项由用户拍板，禁止改为盲发按键。

---

### 阶段 1：加固逐字上屏层（应对未来 App 更新）

**目标**：把目前散落在 `PTTSettings.swift` 中的 App 特化逻辑收拢成结构化适配器，并内置 AX 诊断工具，避免目标 App 每次小版本更新就整体失明。

**涉及文件**：
- [tools/PTTSettings.swift](tools/PTTSettings.swift)
- [tools/build_ptt_settings.sh](tools/build_ptt_settings.sh)
- 新增随包工具：`tools/inspect_ax_target.swift`（随 App 签名打包到 `Contents/Helpers/`）

**执行步骤**：
1. **抽象 `TargetAdapter`（按 App 配置）**：
   - 将分散的 `targetApp == .antigravity` / `switch targetApp` 收拢为统一结构体/配置表，每个 App 明确声明：
     - `bundleIdentifier`、显示名称、群名匹配关键词；
     - `composerHints`、排除关键词（如 `editor`、`terminal`、`search`）、聊天输入区域比例与探测点；
     - `enableWebAccessibility`（是否设置 `AXManualAccessibility` / `AXEnhancedUserInterface`）；
     - `textReadStrategy`（直接 `AXValue` / 优先 `AXStringForRange`）；
     - `backspaceVerifyStrategy`（严格文本同步 / 允许 `AXValue` 缓存滞后但光标严格逐字回退）；
     - `submitKey`（默认 Return 键 36）。
2. **定位分级兜底与结构化诊断**：
   - 统一 5 级定位管线：`当前焦点及其可编辑祖先` → `窗口底部网格 hitTest` → `受限 BFS DOM 遍历` → `安全点击输入区表面后重检` → `提示手动选择输入框`。
   - 任意级别失败时在日志中明确输出：目标 App 版本号（`CFBundleShortVersionString` / `CFBundleVersion`）、窗口数、焦点角色、各级别候选数。
3. **版本变更感知**：
   - 用 `UserDefaults` 记录每个 `TypingApp` 上一次成功定位时的版本号；启动时若检测到版本变更，在日志输出提醒「`{App}` 已从 `{旧版本}` 更新到 `{新版本}`，如定位异常请先运行 AX 探测」。
4. **AX 探测工具入库**：
   - 在 `tools/` 新增只读探测 helper，通过 `build_ptt_settings.sh` 随 App 同一证书签名（或在 PTT App 内提供一键「导出当前目标 AX 诊断」按钮），输出前台/目标 App 窗口标题、可编辑候选节点的 `AXRole` / `AXSubrole` / `AXIdentifier` / `AXPlaceholderValue` / `AXDescription` / `frame` / `AXValue` 可读性 / `AXSelectedTextRange` 可读性。
5. **编辑与恢复逻辑统一**：
   - 结束词删除、删字、删段、清空、撤销统一走同一套「实读文本 + 光标核对 + 缓存滞后映射」通道；
   - 顺手复核交接中记录的 Codex「清空草稿」偶发 `快捷指令未完成 · 草稿已备份` 问题。

**验收标准（DoD）**：
- Codex 与 Antigravity 各自完成 1 轮完整回归（含普通上屏、「完毕」发送、删除 N 个字、删除上一段、清空草稿、撤销上一次、窗口最小化恢复）；
- 故意关闭目标聊天页触发定位失败时，日志能清晰指出卡在哪一级以及 App 版本号；
- 随包 AX 探测工具可正常导出两款 App 的输入框结构；
- 提交本阶段源码。

---

### 阶段 2：多群自动跟随（方案 B）

**目标**：用户在实体对讲机切换频道说话时，Mac 无需人工点击，BlueStacks 自动切到对应的小米对讲机群，PTT App 自动同步切换目标客户端（Codex / Antigravity），且不串台。

**涉及文件**：
- [tools/ptt_group_channel.py](tools/ptt_group_channel.py)（或拆出群切换与轮询模块）
- [tools/PTTSettings.swift](tools/PTTSettings.swift)（监听群变化事件、在空闲态安全切换 `TypingTarget`）
- [tools/ptt_to_codex.py](tools/ptt_to_codex.py)（与 App 协作确保切群/切目标期间不混流）

**执行步骤（必须按 2a → 2b → 2c → 2d 顺序推进）**：

1. **2a 可行性实测（只调查，先不写业务代码）**：
   - 在 BlueStacks 停留在 `codex` 群时，用实体对讲机在 `Antigravity` 群发一句短语音（再反过来测一次），通过 `hd-adb` 实测并记录到交接文档：
     - 小米对讲机（`com.ifengyu.intercom`）是否发出系统通知（检查 `hd-adb shell dumpsys notification --noredact | grep -A 20 ifengyu`）；
     - 群聊页面顶部/返回按钮是否有未读角标或浮层提示（`uiautomator dump` 对比前后 XML）；
     - 群列表页各群项的 `resource-id`、未读红点/最新时间/正在讲话状态标识；
     - B 群来消息时，BlueStacks 是否直接把 B 群音频播进 BlackHole 2ch，还是完全静音不播；
     - 从实体按键到 ADB 检测到 B 群信号的端到端延迟（毫秒）。
   - **止损门禁**：如果实测发现停在 A 群时，B 群既不播音、也无通知、也无角标/日志信号（任何非切回列表的被动信号都不存在），**立即停止并向用户汇报实测证据**，讨论替代方案（如短暂轮询群列表或硬件/双实例评估），不要凭空假设。
2. **2b 群切换器（ADB 控件定位）**：
   - 基于 2a 确认的信号，实现受控切群：返回群列表 → 按控件 `resource-id` 与群名文本精确点击目标群（严禁硬编码屏幕坐标）→ 校验 `topbar/title` 已变为目标群名 → 上报新群名。
   - **安全约束**：
     - 正在听写（`handsFreeActive`）、收尾、补听或草稿编辑期间**禁止切群**，待当前轮次回到待命态后再执行；
     - 加切群防抖（例如 ≥ 2 秒），防止两群同时来语音时来回抖动；
     - ADB 断连时复用 `hd-adb connect 127.0.0.1:5555` 自动重连，连续失败在界面明确提示。
3. **2c 首句完整性评估与处理**：
   - 记录切群前到达的第一条语音是否因切群耗时而丢失；
   - 如小米对讲机进入群聊后不会自动补播未读首条，评估通过 `uiautomator` 定位最新一条语音气泡并点播回放的可行性；若点播存在误点旧语音风险，至少在日志明确提示「已自动切至 `{群名}` · 切群前首句可能未播放，请重说」。
4. **2d 路由与草稿隔离衔接**：
   - 群切换完成后，PTT App 在待命态自动将 `typingTarget` 切换为新群对应的目标客户端（Codex / Antigravity），并保持两个客户端原有未发送草稿互不覆盖、互不串台。

**验收标准（DoD）**：
- 在不手动操作 Mac 的前提下，实体对讲机在 `codex` 群 ↔ `Antigravity` 群之间来回切换各至少 3 次；
- 每次语音只进入对应客户端输入框，零串台；
- 首句正常上屏或按明确规则提示；
- 2a 实测结论与本阶段代码一并提交。

---

### 阶段 3：真实录音样本与自动化回归测试

**目标**：用来自本机 BlackHole 2ch 的真实音频样本建立离线可重复测试，避免每次调优滴声或切段参数只能靠人手按对讲机盲测。

**涉及文件**：
- 新增：`tests/`（或 `tools/tests/`）自动化测试脚本（只提交测试代码和可公开的合成样本；真实人声录音留在 `.ptt-runtime/samples/` 等 Git 忽略目录，不入库）。
- [tools/ptt_to_codex.py](tools/ptt_to_codex.py)、[tools/ptt_command_buffer.py](tools/ptt_command_buffer.py)

**执行步骤**：
1. **短采集真实样本（留在本机）**：从 BlackHole 2ch 采集覆盖以下 5 类场景的短 PCM 样本（每类 3–5 段）：
   - 实体 PTT 按下滴声（含首句、连续按、紧接开口说话、带静噪底噪）；
   - 实体 PTT 松开滴声（含尾音无缝衔接）；
   - 纯人声（含叠字、短句「完毕」、群内他人长元音，用于验证误触发为 0）；
   - 补听期间新到达的语音（用于验证双通道缓存顺序与防重复）；
   - 环境底噪 / 空载静噪。
2. **编写自动化回归套件**：
   - 覆盖 `PTTChime` 按下/松开召回率与误触发率；
   - 覆盖 `monitor_hands_free`（滴声剔除、句首预录、12 帧松开保护、0.30 s 防抖、排队回放顺序）；
   - 覆盖 `ptt_command_buffer.py` 结束词与四类语音编辑口令。
3. **评估豆包结束词误识别**：
   - 统计实机日志中「完毕」被误识别为「关闭」等词的频率；若频繁发生，评估可配置的结束词别名（需附加严格边界条件，例如仅允许单独一句话且有待发送正文时才触发，防止日常对话说「关闭」误发消息）。

**验收标准（DoD）**：
- 一条命令可运行全部自动化测试且 100% 通过；
- 真实样本集上按下/松开滴声召回率与误触发率有量化记录（写入交接文档）；
- 提交测试脚本（确认无真实录音和敏感文本被 `git add`）。

---

### 阶段 4：长时稳定运行与 `v0.2.0` 发版

**目标**：消除长时运行隐患，完成 24 小时待命验收并固化稳定版本标签。

**执行步骤**：
1. **解决 SoundSource 试用版 20 分钟加噪限制**：由用户决定购买 SoundSource 授权，或更换为无试用限制的 per-app 音频分流方案；切换方案后重新做双通道隔离验证（16ch 不串回 2ch，系统提示音不进 2ch）。
2. **补听与迟到文字实机验收**：
   - 实机验证「补听第一段期间说出第二、第三段」的顺序写入与防重复；
   - 验证「免按退出后迟到文字」与补听之间的竞态保护。
3. **24 小时待命实测**：
   - 记录基线与 24 小时后的内存（RSS / 压力）、CPU、ADB 掉线及自动重连次数、AX 定位恢复次数、误触发次数。
4. **文档收口与打标签**：
   - 更新 [HANDOFF-PTT-CODEX-MAC.md](HANDOFF-PTT-CODEX-MAC.md) 全部验收证据与当前基线；
   - 按项目约定打带说明的 Git 标签 `v0.2.0`。

**验收标准（DoD）**：
- SoundSource 加噪限制已彻底解决；
- 24 小时待命期间不崩溃、不锁死、次日直接按实体 PTT 可正常上屏发送；
- Codex 群、Antigravity 群全量回归通过，已打 `v0.2.0` 标签。
