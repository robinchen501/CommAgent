# CommVM 小米回传交接 · 2026-12-16

**接手目标是消除实体机持续沙沙声，同时保留已恢复的清晰人声。** Robin 只有一台小米公网对讲机。两次授权的群测试已用完。先分析本地证据，不自动重发。不要把缓存验收通过写成实体机零噪声。

## 工作位置和边界

- Mac 主目录下的 codex/duijiangji 为原仓库，本轮检查时在 feat/ola-radio，另有未跟踪的 docs/TWO-WAY-VOICE-CHALLENGES.md。只读该文档第 3 节，避免重复七组无效实验。先读 AGENTS.md、HANDOFF-PTT-CODEX-MAC.md 和实验分支 tools/commvm/README.md，检查 git status --short。
- 实验工作树为 ~/.codex/worktrees/commvm/duijiangji，分支 codex/commvm-v044，交接前代码 793fced，已包含本地 main v0.4.4 的 73d926a。新开发前核对最新 main，保留他人改动。只在独立分支开发，验证后仅本地提交相关源码和文档。禁止修改 main、既有标签、推送 origin 或覆盖签名 CommAgent.app。运行文件、证书、音频、账号、群数据和日志不进 Git、不外传。
- 稳定入站为 Android 35 → scrcpy → Telemic → 豆包 → 多 Agent，生产 ADB 5039 / emulator-5566。保持 UU 能听 Mac 其他声音、听不到群语音。不要改系统输入输出、占用 Telemic、重启生产实例或全局 kill-server。实验只用 5059 / emulator-5588，单独验证后再考虑集成。

## 关键结果

旧样本有约 25 Hz 周期干扰，历史缓存有约 1.25 倍时长迹象。旧 256 点与 320 点帧边界错位是推测，未证明小米内部读取方式。独立 MIC 和编码测试曾在两种 HAL 下均通过，不能替代小米实测。

本轮 Android 35 实验机运行小米 com.ifengyu.intercom。两次发话都记录到 CommVMInputV1 rate=8000 frames=160 periods=2 size=80 buffer=160。首轮用户反馈“清晰很多了，起码是正常的”，复测“有沙沙的底噪，但是声音是清晰的”，随后确认“沙沙声一直存在”。尚未区分仅发射期间、松键后或待机也有。未同步采集实体机扬声器。

| 本机缓存 | 时长 | 包络相关 | 对齐偏移 | 首尾相对增益 | 结果 |
|---|---:|---:|---:|---:|---|
| authorization.amr | 2.16 s | — | — | — | 授权时近静音，排除 |
| trial.amr | 6.36 s | 0.9558 | 280 ms | 0.973 / 1.023 | 通过 |
| repeat.amr | 6.38 s | 0.9752 | 300 ms | 0.953 / 1.020 | 通过 |

偏移是参考句和缓存的相对位置，不能当作端到端延迟。clip_check 的 quiet=0 只覆盖对齐后首尾各 140 ms。两条最后 300 ms 解码为零，不能排除接收端、网络转码或语音期间的噪声。两条都有 169 个 AMR-NB 类型 6 帧、23 个 SID 帧和 126/127 个无数据帧。SID 的存在不证明舒适噪声就是根因。

20 ms 包络范数相对原始 test.pcm 约 1.895 / 1.887 倍，峰值约 0.877 / 0.902 满量程。以原音乘二做离线 AMR 对照约 1.958 倍。不能据此认定小米自动增益或削波。活跃帧 2.5–4 kHz 能量占比原音约 −16.8 dB，两条约 −22.5 / −22.1 dB，尚无整体高频抬升证据。

## 本机复核，不发射

以下路径相对原仓库，不是实验工作树。短期运行目录可能变动，缺文件先核对，不重新生成覆盖。以下命令仅解码已有测试文件。

```sh
cd "$HOME/codex/duijiangji" || exit
export LAB="$PWD/.ptt-runtime/voice-lab"
export PYTHONPATH="$LAB/commvm.elGlwm/tools/voice_lab:$LAB/../grpc_gen"
"$LAB/../venv/bin/python" -B - <<'PY'
import os, check, numpy as np
from pathlib import Path
lab = Path(os.environ["LAB"])
check.RT, check.LAB = lab.parent, lab
from clip_check import read_clip, validate
x = np.fromfile(lab / "test.pcm", "<i2")
assert len(x) == 36080
for name in ("trial.amr", "repeat.amr"):
    y = read_clip(lab / "handset.OrTjFQ" / name)
    print(name, len(y)/8000, validate(x, y))
PY
```

本机取回产物在 LAB 下 commvm-result.8dfdfed0/android.hardware.audio@7.1-impl.ranchu.so，SHA256 已复核为 69cf5e277b392358af3d8d467057fe9bd1ed40e726f54bb2eb0be0a77ce76e10。此为文件校验值，运行配置以当轮日志为准。不要仅凭标记认定二进制完全一致。保留 handset.OrTjFQ 目录及单次标记。仅有 Git 克隆无法恢复本机完整环境。

## 成功发话条件，供后续获准复测

1. 用 LAB/api35/sdk/platform-tools/adb 指定 -P 5059 -s emulator-5588，确认 emu avd name 为 CommVM，媒体静音。系统 RECORD_AUDIO 和小米应用内声音收集同意是两层授权。第一次按键被 PermissionRequestActivity 拦截，injectAudio 超时。遇到此情况先释放、核对前台和新增缓存，禁止盲重试。
2. 仅在用户明确许可后核对前台完整类名 com.ifengyu.intercom.ui.talk.TalkActivity、标题 codex、启用的 ll_hold_on_to_speak。由实时控件边界取中心，禁止固定坐标。记录 /sdcard/Android/data/com.ifengyu.intercom/cache/speech 发话前文件集合。
3. 本轮用临时脚本，未封装进 App。实验 gRPC 为本机 8568，双向 TLS 材料仅在本机 handset.OrTjFQ。禁用重试，每次授权独立排他标记。sendTouch 按下后等 300 ms，调用 check.stream_pcm 发送 700 ms 零样本 + test.pcm 原字节（8 kHz、单声道、PCM16LE、4.51 s）+ 300 ms 零样本。每包 320 字节，按模拟器流控，保持 RPC 到播放后约 180 ms。finally 必须释放。核对唯一新增缓存，连续两次读取稳定再验收，不确定发送结果时不重发。

## 推荐下一步

1. 先离线逐帧标注语音、SID、无数据和停顿，比较解码噪声频谱、连续性与原音、同码率 AMR 对照。保留当前基线。不要仅靠首尾静音判定通过。
2. 请用户区分待机、发话前静音、字间、发话尾静音和松键后。若能采集实体机近场录音，固定音量和距离，用同一段录音覆盖待机和发话。用户不在设备旁时先完成离线工具。若仅实体端有噪，优先检查接收端播放和静噪行为。
3. 新群发须单独获准。下一次仅改一个变量，建议同一句输入降低 3 dB，其他参数和接收音量不变。比较语音与噪声相对变化，若只降低人声则恢复基线。保留句首尾、没有旧周期声、用户确认停顿和讲话均舒适、无外放和 UU 串音后才能判定通过。
4. 参考 feat/ola-radio 的 494b990。Ola 原生客户端接收 Telemic 48 kHz 单声道、10 ms 推流，实体宝锋反馈清晰。可借鉴半双工和前后留白。它绕过 Android，无法证明小米问题源于声道数。不要直接复用其鼠标坐标或改动现有入站。

## 离线噪声复核与减益对照

在实验工作树 tools/commvm 下运行，RT 指向原仓库的 .ptt-runtime。只读取已授权的两条录音。

```sh
RT="$HOME/codex/duijiangji/.ptt-runtime"
"$RT/venv/bin/python" -B hiss_probe.py "$RT" "$RT/voice-lab/handset.OrTjFQ/trial.amr" "$RT/voice-lab/handset.OrTjFQ/repeat.amr"
```

按包络对齐后，每条有 114 个活跃帧和 24 个句内停顿帧（每帧 20 ms，参考帧及前后帧标准差均低于 30 个 PCM 单位）。两条人声中位电平 −14.67、−15.06 dBFS，停顿 −72.32、−70.34 dBFS。high_dbfs 是 2.5–3.9 kHz 频段电平，包含齿音，不能视作纯噪声。−120 为报告下限。此分析不能覆盖实体接收端。

本机已用 --prepare-minus3 排他创建 voice-lab/test-minus3.pcm。与原句同为 36080 点，实测 −3.000005 dB。重复创建会拒绝覆盖。仅供另行授权的 A/B 测试，尚未发射，默认增益未改。比较时仅替换注入字节，按原参考句对齐，同时比较人声和停顿，避免将整体变小误判为降噪。

## 试听选定版本（取代上文待验证状态）

Robin 在原版和 −3 dB 多轮实机对比后选定 −3 dB。最后一次该版本缓存 6.36 s，包络相关 0.9619，首尾增益 0.947 / 1.059。用户觉得沙沙声减轻，未确认完全消失。

后续默认用 reply_gain.prepare_pcm(raw) 对原始 PCM 处理一次。与本机已试听 test-minus3.pcm 的 72160 字节逐一相同。reply_queue.py 和 routed_reply.py 已在分帧前应用，保留 --original 对照。临时实机脚本若直接接受原始 test.pcm，应先调用 prepare_pcm。若输入是上述工具的输出或 test-minus3.pcm，则直接送入 stream_pcm，切勿再次衰减。稳定 App 未集成，禁止据此自动发话。

## P0–P5 实验集成 · 2026-12-16

仅在 codex/commvm-v044 工作树构建，原仓库 App 不动。独立测试包使用临时签名，可能需要重新授权。不能与生产监听并发。未做实机自动发射，未证明底噪消除、句首问题已解决或资源占用降低。

- P0：hiss_probe.py 用整句增益归一化首个活跃帧起 200 ms 的音量，低于 0.70 标记。8 条缓存仅 original-ab 异常（0.448）。radio_tx.py 要求按下前未录音，按下后两秒内看到小米 RECORD_AUDIO 的 running 状态才注入，保留 700 ms 引导静音。需核对实际 AppOps 输出，无法确认就释放，不自动重试。
- P1：保留 −3 dB。可选停顿处理只对连续三帧 RMS 低于 32 的内部区间柔和衰减，不承诺消除接收端扬声器底噪。默认关闭。
- P2/P3：仅支持 Android 实时入站、明确的同群按下事件和 Codex 正常输入框结束词提交。切群首段缓存补播、纯电平触发、其他 Agent 和辅助输入不发射。读取绑定聊天新增的本机 JSONL，按正文摘要、轮次、最终回答和完成事件校验，最多等 180 秒。多用户输入、超长、切群或新按下取消等待。发射期间继续排空入站，丢弃同群事件，结束后保护 800 ms。此间其他同群发言也可能漏收。用 macOS 本地中文音色，未接入云端晓晓。不可将“注入结束”视为对方收到。
- P4：监听完成记录限制 256 条。smoke.sh 新增 COMMVM_PRESET=lean，仅用于空闲隔离实验，申请 1 核 1536 MiB lowram，保留 balanced。未启动负载对照，不将申请值当作 RSS。
- P5：独立工作树下 .ptt-runtime 使用独立设置、avd-lab/use-live 和共享排他锁，依赖指向本机 venv、SDK、scrcpy、grpc_gen、lib 和本次实验 voice-lab/tx-profile。只在已确认原有 5566 入站稳定且独立 5588 具备静音、登录、群名、麦克风双层授权、定制 HAL 和本机双向 TLS 8568 后试用。检查 openssl x509 -in .ptt-runtime/voice-lab/tx-profile/cert -noout -dates。本轮证书 2026-12-17 07:28:21 UTC 到期，届时按实验启动流程配对更新服务端和客户端，勿关闭证书验证。端口探测不证明握手成功。
- 经用户明确同意后在「双向语音」开启生成和本次发射，绑定 Codex 完整群名及指定聊天 UUID，保存后点「启动」。默认不发射，停止后需重新开启保存。先仅测试一条非敏感短回复，核对句首、停顿、回声、松键和 UU 隔离。未获新授权不发消息。用完停止监听，退出实验 App，不动正式包。

## 2026-12-16 单机修正（取代上文双实例要求）

实验版启动、停止、查群、scrcpy 和回传统一使用 CommVM 5588 / ADB 5059 / mTLS 8568。不要再启动 PTTRealtime 5566，也不要用 launchctl submit 启动模拟器，后者退出后会被重新拉起。实验版沿用 avd-lab/use-live 作为功能开关，实际 AVD 从 voice-lab/tx-profile 的真实目录读取，SDK 位于其父目录 api35/sdk，保留自定义 images、-no-audio 和双向证书。未配置时禁止回退至生产实例。

已核对 CommVM、codex 群与 scrcpy PCM 帧。单机收音期间 Android 采用 remote_submix，不能强制静音整个媒体流。回传前检查全局媒体静音或仅 remote_submix 且扬声器索引零，其他路由拒发。未做在线双向语音测试。实验 App 仍需在界面核对目标客户端，当前群名不代表一定选中了 Codex 客户端。
