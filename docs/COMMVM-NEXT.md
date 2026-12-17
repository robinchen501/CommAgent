# CommVM 短交接 · 2026-12-16

**最新实机确认 · 15:57 PST**　代码 749f04e，留存标签 `commvm-clear-warmup-20261216`。Robin 确认「可以了 声音清晰完整」。下方阻塞与待验证描述为此前记录。

本地连续 10 次回录通过后，使用 −3 dB 参考句，检测小米录音活跃后等待 300 ms 并复查，再注入。一次授权发话正常松键，唯一新增缓存稳定，6.42 秒，峰值 20336，包络相关 0.9664，归一化句首 0.865。实验入站监听暂停，直接调用实验分支 radio_tx.transmit。尚未验证长时间双向运行，未确认底噪消失。该次授权已用完，不自动重发。

在 `/Users/robin/.codex/worktrees/commvm/duijiangji` 的 `codex/commvm-v044` 分支继续。已包含 v0.4.4 基线 73d926a。先读 AGENTS.md、HANDOFF-PTT-CODEX-MAC.md 和 docs/HANDOFF-COMMVM-XIAOMI.md，检查 git status。主目录另有其他分支在用。

**目标** 恢复 AI 中文语音经 CommVM 回传小米实体对讲机。曾多次清晰，用户选定降 3 dB 版本。保留入站实时听写与 UU 隔离，只用 CommVM emulator-5588，ADB 5059，gRPC 8568。不要启动 5566。

**阻塞** gRPC 返回 OK、AAudio xruns=0 时，连续两轮录音峰值仍仅 7/32768。重启后一度有人声，随后又静音。改发送节奏未解决。日志有 fwd 单采集通道警告，因果未证实。

**进度** c59e89c 修复跨线程轮询。3c9e4e1 在 tools/commvm/radio_tx.py 加入按键前自检，15 项测试通过，5588 本地探针已拦截静音。尚未验证运行中的 App 加载新代码。每次自检约 6 秒，且另开一次录音，需排查是否消耗唯一正常的首轮。

**下一步** 先核对实例、证书有效期、tx-profile 与探针。只调用 preflight，勿调用 transmit。对比首轮和后续轮次的录音流开关、fwd 注册释放、HAL 非零帧及回录波形。连续 10 次本地回录都有人声、句首完整且匹配参考后，再请 Robin 授权群测试。不要直接运行会切飞行模式的 quality_trial.py。

不改 main、标签、正式 App，不推送。只本地提交验证过的源码与文档，排除运行文件、录音和隐私数据。

## 2026-12-16 15:44 PST 更新

先看 docs/HANDOFF-COMMVM-XIAOMI.md 的实机试听记录。已验证清晰人声，继续使用 −3 dB。原始周期杂音、试听时的沙沙声和本轮近静音分别跟踪。

- 冷启动前 5588 有实验入站监听。回录峰值 7，AAudio xruns=0，Android 日志出现 pcm_readi I/O error 和 TinyalsaSource 补静音。manual.log 包含不同进程的记录，无法把 fwd 警告归到本次失败。
- 经授权暂停实验监听并冷启动同一 CommVM，保留原镜像、-no-audio 和 mTLS。将 Android 媒体静音后，运行 .ptt-runtime/venv/bin/python -B tools/commvm/local_probe.py。10/10 通过，包络相关 0.966–0.993，归一化句首 0.962–1.041。随后同一实例保持媒体静音，用 ptt_android_live.scrcpy_raw_pcm_stream 持续排空 remote_submix，再跑 10/10 通过，相关 0.934–0.991，句首 0.981–1.041。20 次峰值均 18966。未按键、未发群。工具首次失败即退出。
- 没有证据表明自检必然耗尽首轮或 scrcpy 单独触发静音。暂停监听和重启同时改变，未确定恢复原因。未覆盖实际入站音量、长时间运行、异常取消后再开流或小米录音。下一步保留原参数，先对照完整入站路由及取消后的下一轮，按进程和时间关联 HAL、模拟器及回录记录。群测试仍须另行授权。实验监听暂停，恢复时核对 remote_submix 音量及扬声器零音量。

## 15:46 实机失败与启动时序修正

一次授权已用完。自检通过，随后小米 Java AudioRecord 启动初期连续报 recorder read none frame，injectAudio 超时，已释放。新增裸 AMR 缓存 7.62 秒，峰值 8，用户确认无声。此次未见之前持续的 HAL I/O 错误。不要把两种故障合并定性。

同一连接间隔 2.3 秒顺序回录两次均通过。将本地探针显式等待从 300 ms 降到 10 ms（另有状态检查耗时）复现 DEADLINE_EXCEEDED。旧成功脚本按下后等 300 ms。现保留录音状态门槛，首次活跃后再等 300 ms 并复查，期间可取消。18 项测试通过。常规探针 10/10 通过，另以本地探针代替触摸和小米录音，在同一连接先自检再执行修改后的 hold，相关 0.9754。尚未验证新时序在小米客户端的效果。勿自动重发。

## 实验 App 联调

实验 App 通过工作树 tools/start_codex_voice.sh 动态加载 Python。启用回传时启动检查已绑定聊天和 mTLS，录音活跃后等待 300 ms。入站路由异常或静音时不报告 READY。发话后核对唯一新增、稳定的数字文件名缓存，解码对照本次 PCM，结果仅说明本地录音情况。未通过完整实机测试前不合并 main。

本次单轮验收在实验工作树 .ptt-runtime 放置 reply-once 标记。存在时首次发射尝试前排他创建 reply-once.used，超时也不重发，重连不重置。两文件仅在本机。后续另行授权测试需先停止监听，保留 reply-once，归档 used 标记后再启动。无 reply-once 标记时沿用 App 原有每次启动显式授权方式。
