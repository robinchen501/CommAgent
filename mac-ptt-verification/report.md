# Mac 小米对讲机群语音验证

## 1. 本机与工作区

2026-12-08（PST）。Mac mini（Mac16,10），Apple M4，24 GB 内存，macOS 27.2.1（26B131），交流电供电。数据卷可用约 385 GiB。项目与上级目录未发现 AGENTS.md。按交接文档在当前项目新建本报告及证据目录。已检查系统和用户应用目录以及 Spotlight，未发现已安装的 BlueStacks。

## 2. 启动前基线

已打开活动监视器；数值来自命令行采样。采样时间 01:26:02–01:29:05，共 7 次。WindowServer 和 Codex 进程在多个样本中处于 CPU 占用前列。命令行内存余量指标未换算成活动监视器的压力颜色。能源列采用 `top` 的进程 POWER 代理指标，未记录活动监视器的 Energy Impact 列。

| 阶段 | CPU | 内存压力 | 已用交换 | 能源影响 | 体感 |
| --- | --- | --- | --- | --- | --- |
| 启动前约 3 分钟 | 用户 5.57%–7.25%，系统 4.17%–5.64%，空闲 87.79%–90.21% | 压力颜色未记录；`memory_pressure -Q` 各样本报告 80% | 0 MB | WindowServer 的 `top` POWER 为 29.7–92.8 | 未确认 |
| 启动稳定后空闲 5 分钟 | 全机空闲 78.79%–87.36%；BlueStacks 0.8%–4.0% | 正常（1）；进程 8.55–8.58 GiB | 0 MB | BlueStacks POWER 1.4–4.8 | 未确认 |
| 语音点播约 2 分钟 | 全机空闲 73.96%–87.96%；BlueStacks 0.9%–66.7% | 正常（1）；进程 8.55–8.65 GiB | 0 MB | BlueStacks POWER 1.5–67.0 | 出声和机身体感未确认 |
| 点播后空闲 5 分钟 | 全机空闲 85.22%–87.96%；BlueStacks 0.8%–2.7% | 正常（1）；进程约 8.56 GiB | 0 MB | BlueStacks POWER 1.7–3.4 | 未确认 |
| 退出后约 2 分钟 | 全机空闲 88.99%–90.85%；BlueStacks 进程已退出 | 正常（1） | 0 MB | BlueStacks 无进程采样；WindowServer POWER 36.6–44.2 | 未确认 |

[基线日志](evidence/baseline.txt)

## 3. BlueStacks Air

本机满足官方列明的芯片、系统版本下限、内存和磁盘要求。官方发布说明列出 5.21.795.7549。官方下载端点跳转到 1,030,086,961 字节的安装包，已完成下载。安装包由 now.gg, Inc.（UJYFHY4XNR）签名并经 Apple 公证，Gatekeeper 评估通过。用户已完成 macOS 安装授权。已核对已安装版本 5.21.795.7549、团队 ID UJYFHY4XNR，并确认 BlueStacks Air 可进入主界面。

[官方规格](https://support.bluestacks.com/hc/en-us/articles/32272913555597-System-specifications-for-installing-BlueStacks-Air) · [发布说明](https://support.bluestacks.com/hc/en-us/articles/32646860057357-Release-Notes-BlueStacks-Air) · [官方安装包](https://ak-build.bluestacks.com/public/app-player/mac/nxt_mac2/5.21.795.7549/af66de44892346fda48a77cf7df20d62/BlueStacksInstaller_5.21.795.7549.pkg)

[签名证据](evidence/bluestacks-signature.txt) · [Gatekeeper 结果](evidence/bluestacks-gatekeeper.txt)

## 4. 官方 Android App

小米应用商店页面列出包名 `com.ifengyu.intercom`、版本 2.24.20、开发者西安蜂语信息科技有限公司。已从小米页面下载 105.8 MB 官方 APK，读取清单确认包名和版本，versionCode 为 550，SHA-256 为 `eba795bea228ff5a5d68f228214a3e4af552649f9931506eaae42d49e6c8d6c6`。已通过 BlueStacks APK 安装入口装入，应用列表显示 Mi PTT。[小米应用商店](https://app.mi.com/details?id=com.ifengyu.intercom)

[APK 核验日志](evidence/xiaomi-apk.txt)

## 5–7. 业务验证、资源短测和收尾

App 已打开至首次启动的用户协议和隐私政策页，用户已本人处理协议并完成登录。已确认进入 `codex` 群。群会话起初只显示入群记录，空闲观测期间收到一条 4 秒语音。已从群消息列表点击该语音并重复点播，未看到界面报错。现场实际出声及清晰度待用户确认。将结果暂列为部分通过。

按用户后续要求将 BlueStacks 内 Android 首选语言从英语（美国）切换为简体中文（中国），确认 App 设备页显示中文，登录状态保留。这是用户要求保留的语言偏好。

空闲、点播和回闲分别采样 11、25、11 次。语音阶段包含重复点播之间的间隔。进程内存沿用 macOS `top` 的 MEM 口径。首轮基线和正式测试相隔数小时，系统 CPU 受同时运行的其他进程影响。未取得温度传感数据。

[空闲日志](evidence/idle.txt) · [点播日志](evidence/playback.txt) · [回闲日志](evidence/recovery.txt)

已正常退出 BlueStacks，复查未见 BlueStacks 或 qemu-system 进程。四段采集均已结束。本轮没有调整音频、网络、电源、SIP 或 Gatekeeper，无临时设置需要恢复。保留已安装应用及用户指定的简体中文。未发送群消息、使用麦克风或连接蓝牙。

[退出日志](evidence/exit.txt)
