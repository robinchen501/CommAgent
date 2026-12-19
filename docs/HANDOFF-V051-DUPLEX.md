# CommAgent 双向语音交接文档（`v0.5.1` / `feat/duplex-voice`）

更新日期：2026-12-19。本交接覆盖当前 CommAgent 双向语音链路、分支状态、开源分发方式、实测结论与下一步待办。

---

## 1. 分支与发布状态

| 位置 | 分支 / 标签 | 说明 |
| --- | --- | --- |
| GitHub `origin/main` | 单向稳定版 | 保持零门槛、100% 官方原版模拟器，未混入任何 HAL / 双向实验代码 |
| GitHub `origin/feat/duplex-voice` | 双向语音开源分支 | 单条干净发布基线 + 后续精简/兼容/节拍修复，已完成全历史隐私扫描（0 命中） |
| GitHub Release `duplex-hal-v1` | Pre-release | 仅提供 **279 KB** stripped AOSP 音频 HAL（`android.hardware.audio@7.1-impl.ranchu.so`）+ `SHA256SUMS.txt` |
| 本地 `main` | `v0.5.1` 及后续修复 | 日常运行分支，正式版 `CommAgent.app` 由此构建 |
| 本地备份 | `.ptt-runtime/backups/CommAgent-v0.5.1.tar.gz` | 已验证签名的正式版 App 本地归档（未入库） |

> 预编译 HAL SHA-256（Android 35 ARM64 rev. 9）：
> `69cf5e277b392358af3d8d467057fe9bd1ed40e726f54bb2eb0be0a77ce76e10`
>
> 免服务器复刻与 AI Agent 执行协议见 [docs/DUPLEX-SETUP.md](DUPLEX-SETUP.md)。

---

## 2. 已完成并实测通过的能力

- **三路双向语音回传**：
  - **Codex / Dot**：支持全双工「Dot 模式」与「普通 Codex 动态双通道」；已兼容新版 Dot 用户气泡 DOM 结构（`AXHeading` 位于 `message-body` 内）及自定义助手改名。
  - **Antigravity**：自动跟随当前聊天，无需手填 UUID。
  - **Muse（`com.meta.endo`）**：从 `AXApplicationLog` 倒序扫描「留下心情」操作栏提取回复（含长回复大节点预算）。
- **按窗口专属触发词 & 主动提醒**：
  - 全局默认触发词 + Dot / Muse / 普通聊天各自独立专属触发词，互不串扰。
  - Dot 定时/推送主动提醒在「Dot 模式」与「普通 Codex 动态双通道」下均支持自动播报。
- **火山引擎 TTS 2.0 + 离线兜底**：
  - 本机 `.ptt-runtime/volcengine-api-key.private.txt`（`0600` 权限，仅留本机），未配置或网络异常时自动回退 macOS 本地 `Tingting`。
  - 软压限适配 8 kHz 信道；默认回复上限 300 字（UI 可调 20～1000 字）。
- **长回复流水线与防断流**：
  - 严格按句切分（每段 ≤ 110 字），首段合成完即开麦、后续段后台并行合成；每段开始时自动顺延 `deadline`；段间冷却 **1.0 s** 避免 QEMU ALSA `pcm_readi (-1)` 竞态。
  - 发射前执行 `wait_capture_release` 等待 8 kHz 录音线程彻底释放；保留本地探针 `300 ms` 预热、实时开麦 `200 ms` 预热。
- **监听期间自动防休眠**：
  - 点击「启动」通过 `ProcessInfo.beginActivity` 阻止 macOS 自动息屏/系统休眠，停止或退出时自动释放。
- **实时对讲机抗抖动节拍（待实体机复听确认）**：
  - 对照测试确认：手机发 → 对讲机实时听正常；模拟器发 → 手机实时听正常；模拟器发 → 对讲机回听记录正常，仅实时听偶发断续。
  - 已在 `tools/commvm/radio_tx.py` 的 `stream_packets()` 中将 `prefill_packets` 从 `10`（200 ms）降为 `5`（100 ms），改为高精度 `20.00 ms` 混合等待节拍，并在延迟 > 40 ms 时重设基准防止追帧连发。
- **模拟器瘦身与端口兼容**：
  - `tools/commvm/debloat_emulator.sh` 可逆禁用 23 个无用 Google 预装应用并关闭动画，配合 `-lowram -memory 1536` 将客户机内存从 `2,532 MB` 降到 `1,507 MB`（实测 759 字 9 段连播 2 分 47 秒稳定，Mac 侧 `vmmap` 物理下限仍约 2.6–3.3 GB）。
  - 未配置 `tx-profile` 时自动回退官方单向 `emulator-5566 / 5039`，配置后自动使用 `emulator-5588 / 5059`。

---

## 3. 接手注意事项与隐私边界

1. **绝不提交/上传**：`.ptt-runtime/`（含 `volcengine-api-key.private.txt`、`CommVM.avd/`、mTLS `cert`/`key`、音频缓存与日志）、`CommAgent.app`。
2. **仅推送到 `feat/duplex-voice`**：不要误推未脱敏的本地 `main` 历史到 `origin/main`；每次推送前用 grep 复核无个人路径、邮箱、账号、密钥。
3. **重编 App**：修改 Swift 后运行 `bash tools/build_ptt_settings.sh` 并校验 `codesign --verify --deep --strict --verbose=2 CommAgent.app`；仅修改 Python 时「停止 → 启动」即可生效。

---

## 4. 下一步建议

1. **复听实体对讲机实时播报**：在 `CommAgent.app` 点「停止 → 启动」后，确认 `stream_packets()` 平滑 20 ms 节拍是否明显改善实体对讲机实时断续。
2. **如需彻底将 Mac 内存降到 < 50 MB**：淘汰本机 QEMU，改为闲置旧安卓机 USB 直连（`adb` + `scrcpy` + 音频回传线）或局域网/云端 Linux Redroid。
3. **如需继续原生 Mac 无模拟器路线**：切回 `feat/ola-radio` 分支排查 Ola Radio 音频隔离问题。
