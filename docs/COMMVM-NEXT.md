# CommVM 短交接 · 2026-12-16

在 `/Users/robin/.codex/worktrees/commvm/duijiangji` 的 `codex/commvm-v044` 分支继续。已包含 v0.4.4 基线 73d926a。先读 AGENTS.md、HANDOFF-PTT-CODEX-MAC.md 和 docs/HANDOFF-COMMVM-XIAOMI.md，检查 git status。主目录另有其他分支在用。

**目标** 恢复 AI 中文语音经 CommVM 回传小米实体对讲机。曾多次清晰，用户选定降 3 dB 版本。保留入站实时听写与 UU 隔离，只用 CommVM emulator-5588，ADB 5059，gRPC 8568。不要启动 5566。

**阻塞** gRPC 返回 OK、AAudio xruns=0 时，连续两轮录音峰值仍仅 7/32768。重启后一度有人声，随后又静音。改发送节奏未解决。日志有 fwd 单采集通道警告，因果未证实。

**进度** c59e89c 修复跨线程轮询。3c9e4e1 在 tools/commvm/radio_tx.py 加入按键前自检，15 项测试通过，5588 本地探针已拦截静音。尚未验证运行中的 App 加载新代码。每次自检约 6 秒，且另开一次录音，需排查是否消耗唯一正常的首轮。

**下一步** 先核对实例、证书有效期、tx-profile 与探针。只调用 preflight，勿调用 transmit。对比首轮和后续轮次的录音流开关、fwd 注册释放、HAL 非零帧及回录波形。连续 10 次本地回录都有人声、句首完整且匹配参考后，再请 Robin 授权群测试。不要直接运行会切飞行模式的 quality_trial.py。

不改 main、标签、正式 App，不推送。只本地提交验证过的源码与文档，排除运行文件、录音和隐私数据。
