# Mac 对讲机语音输入（Codex / Antigravity）· 项目经验总结

整理于 2026-12-10（PST），对应稳定基线 **`v0.2.0`**。本文汇总整套项目从调研、踩坑到跑通「无外放实时取音 → Telemic → 豆包实时上屏 → 自动群名路由」的核心工程经验，供后续迭代与迁移参考。

---

## 一、音频采集与隔离的路线演进（核心突破）

本项目经历过四代取音方案，最终收口到 **Android 35 独立模拟器 + scrcpy 原始 PCM + Telemic**：

| 阶段 | 路线 | 结论与教训 |
| --- | --- | --- |
| 第 1 代 | ADB 轮询公开缓存 / ScreenCaptureKit / Core Audio Process Tap | 公开缓存受限于应用写入时机；ScreenCaptureKit 近静音；Process Tap 零回调 |
| 第 2 代 | BlueStacks + SoundSource 分流至 BlackHole 2ch → PTT → BlackHole 16ch → 豆包 | 跑通了实时打字与补听，但 SoundSource 试用版约 20 分钟会注入噪声，且共用系统音频存在串音风险 |
| 第 3 代 | BlueStacks 静音 + 读取小米对讲机 AMR-NB 缓存 → 解码送 Telemic → 豆包 | 彻底实现 UU 与群语音隔离，但实测小米对讲机在发话结束同一秒才落盘缓存（16 秒发话途中无缓存），无法松手前出字；且 BlueStacks Android 13 的 `r_submix` 模块句柄为 0，不支持 scrcpy 实时音频 |
| **第 4 代（现行最优）** | **Android 35 ARM64 官方模拟器（`-no-audio`）+ scrcpy 3.3.4 原始 PCM → 转换送 Telemic → 豆包** | `r_submix` 句柄正常加载（18），松手前约 3 秒即可逐字上屏；模拟器无宿主外放，UU 可正常听 Mac 提示音且零群语音串扰，不依赖任何第三方收费分流软件 |

### 实测踩出的 3 个音频关键细节
1. **`remote_submix(8000)` 音量与扬声器独立**：Android 15 中 `remote_submix` 初始继承 `default` 音量 `5/15`（约 -32 dB），会把正常语音压到几乎听不见。必须在 `scrcpy` 激活 `remote_submix` 后把它的音量推高到 `≥ 13/15`，并在启动脚本（[tools/ptt_android_live.py](tools/ptt_android_live.py)）中自动检查保底。
2. **静音排空死锁陷阱**：`scrcpy` 在 Android 静音时依然以 50 fps 持续发全零帧。如果发送端按 1.0× 实时节奏消费队列，同时又持续往队列尾部追加新静音帧，预缓冲永远排不空，会拖到 60 秒上限才退出。正确做法是检测到连续静音（或松开滴声）后**立刻停止追加新帧**，仅排空队列里剩余的尾段人声后发 `PTT_DIRECT_END`。
3. **三步分层排查音频故障**：永远按「① 小米群是否收到语音 → ② 模拟器 `AudioTrack` 是否起播且音量正常 → ③ 主机是否收到非静音 PCM」三步排查，三步故障完全独立，切忌混为一谈。

---

## 二、PTT 滴声与信号处理经验

- **物理特征**：实测小米对讲机按下与松开提示音主频均约 **879 Hz**（60–100 ms）；典型按下带 ±35 Hz 调幅边带（但经语音编解码后可能频偏 ±5–10 Hz、单侧边带衰减，甚至近似纯音），松开近似纯音。
- **三个容易踩的坑**：
  1. **非滑动固定缓冲会锁死**：若列表满 5 帧就停收，按下前 40–60 ms 静噪底噪或说话尾音紧贴松开滴声会直接占满缓冲导致漏检。
  2. **死绑固定单频抗频偏差**：60 ms 窗对精确 `879.0 Hz` 做投影，频偏 ±5 Hz 就会跌穿阈值。
  3. **人声与滴声门槛必须分离**：普通人声保持 160 ms 连续有效门槛，滴声单独用窄带频谱特征，不能为抓短滴声把所有短杂音门槛一起拉低。
- **有效方案**：采用 **5 ms 步进、40/60 ms 双滑动窗 FFT 频带占比检测**（主峰 855–902 Hz、±6 bin 带内占比 ≥ 0.80、带外抑制 < 0.06），搭配听写开始 12 帧（240 ms）松开保护与 0.30 s 防抖，并在送往豆包前剔除滴声帧。

---

## 三、macOS 辅助功能（AX）与 Electron 桌面端实战经验

1. **签名身份是辅助功能授权的生命线**
   - 重新构建 `CommAgent.app` 时必须沿用 `.ptt-runtime/signing-identity` 既有证书，不能用临时签名覆盖，否则 macOS 辅助功能权限会失效。
   - 独立的未签名命令行探测工具 `AXIsProcessTrusted() == false`，永远读到 0 个窗口；AX 诊断必须放在已签名 App 进程或随包签名 helper 内完成。
2. **Electron / Chromium 输入框的两大特性**
   - **懒加载 Web AX 树**：冷启动或后台自动更新重启后，渲染进程可能未展开辅助功能树，需主动设置 `AXManualAccessibility` 与 `AXEnhancedUserInterface`，且 DOM 遍历上限要足够越过左侧会话列表。
   - **退格后 `AXValue` 缓存滞后**：在 Antigravity 富文本输入框中，发送 Backspace 后界面文字和 `AXSelectedTextRange` 已同步回退，但 `AXValue` 缓存仍停留在退格前文本，导致结束词只删一字或删字口令后下一轮快照错位。解法是优先用 `AXStringForRange` 读取实时文本，并在「焦点未失 + 光标严格逐字回退」时接受缓存滞后、同时维护滞后草稿映射。
3. **安全输入铁律**
   - 切到前台与文本框获得焦点是两步；发送任何按键前必须确认窗口与输入框身份、选区已收起。
   - 绝不用硬编码屏幕坐标盲点，绝不用「全选 + 回删」作为结束词或快捷指令失败后的恢复动作。
   - 免按快捷键必须用纯修饰键且区分左右（`左 Option + 右 Shift`），避免字母键漏进编辑器。
4. **防范目标 App 后台静默更新**
   - Codex（`ChatGPT.app` / `com.openai.codex`）的 Sparkle 后台自动更新曾导致输入框焦点属性突然变化（`窗口=1(focused=true), 焦点=nil`）。生产使用建议记录稳定版本并评估关闭静默更新，同时在定位失败日志里直接输出前台 App、窗口数与焦点角色。

---

## 四、多目标路由、自动切群与 ADB 稳定性

- **一目标一群 + 群名路由**：音频流本身不带群或发言者身份，采用「`codex` 群 / `Antigravity` 群」物理分群，由 [tools/ptt_group_channel.py](tools/ptt_group_channel.py) 读取当前群名自动匹配目标客户端，并保留界面手动固定目标作为兜底。
- **跨群自动跟随与首条不丢**：实测 Android 35 小米对讲机在非当前群来语音时，会在 `logcat`（`LogUtils-A`）毫秒级打印 `MediaHelper onSpeakEvent`（含 `_groupName` 与 `sid`），并在松手后约 0.8 s 自动下载完成 AMR-NB 缓存（`ExternalMsgHelper taskEnd... COMPLETED`）。利用这一机制可实现「毫秒级感知跨群 → 动态 XML `tv_name` 控件切群（零硬编码坐标）→ `PTT_SWITCH_GROUP` 同步切换上屏目标 → 首条语音解码补播、第二句起实时上屏」。
- **实流低延迟与 7×24 挂机**：起播等待可收紧至 `0.28 s`，预缓冲 > `0.30 s` 时以 `1.20×` 温和追平；外层对 `scrcpy` 断流做指数退避自动重连并重新保底 `remote_submix` 音量。
- **ADB 防串设备与自动重连**：当 BlueStacks（`emulator-5554`）与 Android 35 实验模拟器（`emulator-5566`，5039 端口）同时存在时，`adb devices` 会列出多个设备。所有 ADB 调用必须显式指定端口与序列号；BlueStacks 的 `127.0.0.1:5555` 偶发后台断连时需自动重连。

---

## 五、工程维护与交付纪律

- **本机隐私与运行态隔离**：`.ptt-runtime/`、模拟器镜像、测试 APK、真实录音、转写日志与钥匙串私钥全部留在本机不入 Git；源码、脚本、交接与规划文档纳入版本控制。
- **小步验证与版本留痕**：每完成一项独立改动先跑零音频回归与单元验证，再做真机验证并立即本地提交；确认稳定的里程碑打带说明的 Git 标签（`v0.1.0` → `v0.2.0` → `commvm-lite-v1.1-20261227`），确保随时可无损回滚。

---

## 六、二期（CommVM Lite 全双工双向语音）核心工程复盘（2026-12-16 ~ 2026-12-27）

1. **Android 35 录音 HAL 断流与时钟漂移治理**
   - 原生镜像在长时 gRPC `injectAudio` 下易出现音频输入驱动断流与时钟漂移；通过定制 `fit.so + period_size_multiplier=2`（`buffer=320`）配合 `+5568 ppm` 补偿彻底解决。
   - **重采样器必须用 Sinc 而非线性插值**：`np.interp` 在 `+5568 ppm` 下会在 2.5 kHz 附近产生 44.7% 的 44.5 Hz 振幅颤抖（明显电音/抖动感），替换为 16-tap Blackman-sinc 后彻底消除。
   - **消除 Python GIL 抢占**：后台合成线程里纯 Python 逐样本循环会持有 GIL 40–55ms，导致首段发包间隔偶发 >50ms；将 `reply_gain.prepare_pcm` 和 `reply_queue._normalize_pcm` 全面 NumPy 向量化后，全程发包稳定 `>35ms 0 次`。
2. **macOS 后台 QoS 降频与证书过期坑**
   - **独立 `launchd` `Interactive` 托管**：在终端或 IDE 子进程里运行模拟器，既会随 IDE 重启被杀，又容易被 macOS 降频导致定时器合并；改用 `launchd`（`ProcessType=Interactive` + `LegacyTimers=true` + `AbandonProcessGroup=true`）后实测连续 **34 小时+ 零断流**。
   - **本机 mTLS 证书必须签 10 年（`-days 3650`）**：早期 7 天临时证书到期后 gRPC `8568` 会静默报 `FutureTimeoutError` 跳过全部回传。
3. **首声延迟与 40 秒连播打包平衡**
   - 长回复首段按句界切短（≤ 55 字）先合成先播，可将首声延迟从 ~6.4 秒压到 **~3.5 秒**；同时将 `PREPARED_TTL` 从 `45s` 放宽到 `180s`，避免 AI 深度思考/联网搜索超 45 秒后开播前被迫重跑 8.2 秒本地探针。
   - DRC 压缩后的火山 TTS 句间静音底噪高于 `48`（-57 dBFS），导致打包器找不到内部切点；将静音切点阈值调至 `160` 并将后续分块设为 `115` 字后，续播稳定拼满 **35–42 秒/段**。
4. **切群速度与子进程陷阱**
   - **`adb` 子进程抢占 `stdin`**：`ptt_group_channel.py` 调用 `adb` 未设 `stdin=subprocess.DEVNULL` 时，会抢走 `CommAgent` 管道里的 `"OK\n"` 应答导致 8.15 秒卡死；全部 `adb` 调用补齐 `stdin=subprocess.DEVNULL` 后切群降至 `170–300ms`。
   - **误触自回声过滤**：模拟器短暂误点某群并自纠前，会先触发 `CURRENT_GROUP_RE` 再触发 `MEMBER_LIST_RE`；在 `MEMBER_LIST_RE` 中忽略最近 1.5 秒内由 `CURRENT_GROUP_RE` 记录的群，彻底避免窗口反向弹回误触群。
   - **跨群实时首句保留 `first_sid`**：跨群按住说话不松手触发切群时，首句会由音频帧触发而非补播缓存，必须把 `pending_switch_press` 传给 `bridge.begin`，否则该轮无法启动语音回传。
5. **Electron / Codex / Muse 桌面端实战细节**
   - **启动/切群后首轮必须真实点击**：Electron 切回前台时 AX 会立刻报 `focused=true`，但 Chromium 内部 IME 尚未激活；改为启动或切群后首轮 PTT 自动真实点击一次输入框，彻底消灭首句 `本轮未写入文字`。
   - **粘贴多行文本后的 `AXValue` 滞后**：Electron 粘贴大段文字后可能出现 `selection.location > text.length`，直接拦截会永久死锁；夹紧到可读文本末尾并走 UTF-16 前后缀 diff 即可恢复。
   - **Codex 侧边栏滚动定位**：新版 Codex 顶部 `sidebar-item` 按钮 `AXTitle` 为空，而滚出顶栏的项目行带有非空 `AXTitle`；过滤掉非空 `AXTitle` 行后再按纵坐标取第 2 项（`DOT`），即可在任意滚动状态下精准切入 Dot。
   - **Muse 内存统计必须用 `proc_pid_rusage`**：`ps` 的 RSS 会重复计算约 500 MB 共享框架，使用 `RUSAGE_INFO_V4` 的 `ri_phys_footprint` 才能与 macOS 活动监视器完全一致。
