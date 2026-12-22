# CommVM 初始验证

profile.rs 的 baseline 子命令通过 ps 每秒采样一次，连续五次。仅在单个 ARM64 模拟器运行时使用。现有进程 RSS 约 2.94 GiB，CPU 7.9% 至 13.8%，另一次瞬时读数 41.2%。未标定工作负载，不能作为长期均值。

用 rustc --edition=2021 编译。在独立空白实验目录运行 prepare，将 ANDROID_AVD_HOME 设为该目录并运行 emulator -list-avds。确认只显示 CommVM，重复 prepare 拒绝覆盖。未使用生产用户数据。新配置为 2 核、1536 MiB、540×960、210 dpi。这里是请求值，未验证开机后实际分配量。

下一步在生产监听自然停止后，独立端口启动无窗口、无外放、无账号副本。先测启动和内存压力，再测固定负载。不要复用生产 AVD 或并行抢占。当前仍复用 Android Emulator 和原版 HAL，未修复录音。若研究可配置输入周期，需独立可构建的音频 HAL 与镜像，通过探针同时验证最小缓冲、活跃轨道和连续读结果。不得把 Rust 外层配置当成 HAL 修改。

## 单实例启动前检查

LAB 指向原项目忽略目录 .ptt-runtime/voice-lab 的绝对路径。运行 bash smoke.sh 只检查进程及端口。已有模拟器或监听进程时退出码为 2，进程查询失败时也拒绝启动。bash test_guard.sh 检查六种情形，均不传启动参数。

在原模拟器安全退出后才使用 bash smoke.sh --run。脚本会在新建目录生成空白配置，使用 5059 与 5588 端口，禁用宿主音频和窗口。仅安装自有 RouteProbe，检查分辨率、内存、录音缓冲及测试进程占用。退出时关闭测试进程与独立 ADB 服务。当前仅验证预检、配置枚举、原进程采样。尚未验证真实开机路径或音质。

## 首轮冷启动实测

以 v0.4.4 为基线，顺序测试两个独立空白 API 35 副本，未安装小米客户端。默认 host 渲染，设置 COMMVM_GPU=swiftshader_indirect 可复测软件渲染。两者均出现 Increasing RAM size to 2560MB，生成的硬件配置确认实际分配 2560 MiB，来宾 MemTotal 2532240 KiB。双核、540×960、210 dpi 生效。

| 渲染方式 | 脚本开始至就绪 | 主机 RSS 中位数 | CPU 中位数 | 50 次读取 320 点 |
|---|---:|---:|---:|---:|
| host | 18 s | 5196096 KiB | 22.4% | 2194 ms |
| swiftshader_indirect | 20 s | 5465344 KiB | 67.1% | 2006 ms |

每轮探针结束后短时采样五次。原实例关闭前一次 RSS 4784608 KiB，CPU 10.3%。负载与运行时长不同，不能据此推算长期节省。两者 8 kHz 最小缓冲 512 字节、活跃轨道 384 点。禁用宿主音频，未做小米音质测试。下一步先查自动上调内存的条件，再对相同运行时长、相同负载测量物理内存占用和 CPU。

## 1536 MiB 冷启动对照

本机 Emulator 37.4.3 提供 -lowram。设置 COMMVM_LOWRAM=1 后运行 bash smoke.sh --run 可启用，默认值 0 为对照。保持 host 渲染、2 核、540×960、API 35 空白副本和同一探针。每轮首次采样后再等 20 秒，取 5 次 ps 中位数和一次 vmmap 物理占用。

| 配置 | 就绪 | 生效 RAM MiB | 物理占用 | RSS KiB | CPU | 来宾可用 KiB |
|---|---:|---:|---:|---:|---:|---:|
| 低内存 | 18 s | 1536 | 3.6G | 3447216 | 15.2% | 480660 |
| 默认 | 17 s | 2560 | 5.3G | 5278448 | 17.6% | 1238752 |

低内存组未上调 RAM，物理占用约降 32%。两组 ro.config.low_ram 均返回空，不能假定 Android 框架也进入低内存模式。8 kHz 最小 512 字节、实际 384 点，50 次 320 点读取分别 1994 和 2150 ms。未测音质。每组仅一次短测，CPU 差异不足以下结论。当前只推荐在实验中启用，下一步需测试离线小米应用启动后的内存压力与进程稳定性。

## 小米客户端离线首次启动

设置 COMMVM_APP=1 选择 offline_app.sh，COMMVM_LOWRAM=1 或 0 分别在独立空白副本测试。只安装 SHA-256 匹配的本地 2.24.20 包，先开飞行模式并检查无默认网络，不授予权限、不登录。首次和末次采样核对前台 Activity 与 PID。若发现忙碌，等待确认空闲后再启动下一组。系统禁止读取来宾内存压力文件，改记 dumpsys meminfo 和 /proc/meminfo。

| RAM MiB | 系统就绪 | Activity 启动 | Mac 物理占用 | 后段 CPU 中位数 | 末次 PSS / Swap PSS KiB | 来宾可用 KiB |
|---|---:|---:|---:|---:|---:|---:|
| 1536 | 16 s | 966 ms | 3.6G | 8.6% | 51697 / 33199 | 479904 |
| 2560 | 18 s | 673 ms | 5.4G | 11.3% | 76769 / 161 | 1251568 |

单次短测，均停在 SplashActivity，间隔约 40 秒的两次采样 PID 相同。低内存组占用下降约三分之一，但交换增加。不能推断群聊实时性或长期稳定性。下一步可用 2048 MiB 作为中间档，同等负载复测。暂不更改生产配置。

## 2048 MiB 和 Vulkan 对照

使用 COMMVM_RAM=2048 COMMVM_LOWRAM=1 COMMVM_APP=1 COMMVM_POST_AUDIO=1 bash smoke.sh --run。保持 host 渲染，第二组额外设置 COMMVM_NO_VULKAN=1 请求关闭 Vulkan。仅允许 1536、2048、2560 三档 RAM。App 数据采样完成后再启动自有录音探针。一次测试在安装前退出，增加最长 10 秒的离线确认等待，仍要求无默认网络。

| Vulkan 参数 | 就绪 | App 启动 | Mac 物理占用 | CPU 中位数 | App Swap PSS KiB | 末次可用 KiB |
|---|---:|---:|---:|---:|---:|---:|
| 默认 | 18 s | 1122 ms | 4.5G | 9.5% | 494 | 898956 |
| 请求关闭 | 17 s | 895 ms | 4.2G | 12.9% | 30210 | 804544 |

两组均确认 2048 MiB 生效，SplashActivity 前后 PID 一致，8 kHz 单声道最小缓冲 512 字节，实际 384 点，连续读取 50 次 320 点分别耗时 2019 和 2021 ms。每种仅一次成功短测，不能将交换差异直接归因于 Vulkan。候选为 2048 MiB 加默认 host 渲染。未改变生产配置，未验证已登录群语音、音质或长时间负载。

## 8 kHz 输入周期候选

参考 [LineageOS 22.2 goldfish audio](https://github.com/LineageOS/android_device_generic_goldfish/tree/7c7fcd2760a94e345b02844de3c79e1aff91b845/audio)。不是 SDK 镜像的已证实同版源码。将该目录内原始 primary_device.cpp、talsa.cpp、device_port_source.cpp、util.cpp 放在本地实验目录，用 python3 hal_candidate.py 源目录 不存在的输出目录。脚本校验四个文件并只在输出目录生成候选，保留上游版权头。不要提交生成文件。

默认请求帧数为零时，参考实现把采样率乘时长换算的点数向上对齐到 16 倍周期数。8 kHz 的 15 ms / 4 周期得 128 点，20 ms / 4 周期得 192 点，20 ms / 2 周期得 160 点。候选同步修改输入查询、开流及 TinyALSA 输入周期数。未改变输出参数。若上层指定非零帧数，需另查该分支。五项算术检查通过，仅编译了参考实现的两个计算函数。

下一步在有 Android 平台依赖的 Linux 构建环境编译对应 ranchu 模块，验证空白自建镜像的 HAL 160 点、AudioRecord 最小 640 字节假设，并检查其他采样率、丢帧、静音和实际吞吐。未经验证不能替换生产镜像，不能认定这是小米噪声根因。

## HAL 候选交叉编译与构建边界

在本目录设置 PYTHONDONTWRITEBYTECODE=1，执行 python3 verify_hal.py 源目录 新补丁路径。校验源文件摘要，核对两个输入调用点一致，用简化结构运行提取的帧数和周期表达式。覆盖倍率 1 和 2，输入 8/16/48 kHz、输出 8/48 kHz。输出使用固定帧数检查周期设置，未测试完整输出链路。仅在主机执行，Android 35 ARM64 仅生成临时 ELF 可重定位对象，随后自动清理。补丁已通过参考源码 git apply --check。

build_hal.sh 仅用于独立 Linux x86_64 Android 15 平台源码树。需要 clang++、Python 3、file、readelf 和已完成 envsetup、lunch 的 ARM64 模拟器产品。源码摘要不匹配必须先审查差异。脚本临时应用候选，调用 Soong 编译 android.hardware.audio@7.1-impl.ranchu，检查输出类型及架构，正常退出时反向应用补丁。未构建 legacy 模块。当前仅验证脚本语法与 macOS 拒绝路径，没有执行 Linux 构建、加载或小米测试。运行前需确认所选产品加载该模块。

### API 35 周期数对照（2026-12-15）

仅在空闲时使用独立空白 AVD，设好 LAB 后执行
`COMMVM_LOWRAM=1 COMMVM_RAM=2048 COMMVM_PERIOD5=1 COMMVM_PARTITION=system bash smoke.sh --run`。
将 system 换为 vendor 可做另一组。仅支持已核对摘要的实验 SDK 和支持克隆的 APFS。每次在运行目录克隆一份镜像，只把唯一的 tinyalsa period_count 从 4 改成 5。system 组还需同目录的 SDK 空白加密模板。禁止与 COMMVM_APP=1 同用。

参考代码预测 8 kHz 下 120 帧按 80 的倍数向上取整到 160。分别指定 vendor 和 system 副本，启动配置命中副本，但两组实际均为 HAL 128 帧、活动录音 384 帧，8/16/48 kHz 最小缓冲均为 512/1024/3072 字节。system 组 320 样本每次，2014 ms 读完 16000 样本。运行时 /vendor 来自 dm-4，getprop 未返回周期值。无法确认 HAL 读取了改动，不能据此否定帧对齐假设。下一步在独立平台构建中记录 HAL 实际周期与帧数，先验证加载，再比较静音频谱。本轮未发群语音。

### 8 kHz 候选模块运行判据

build_hal.sh 会核对产物中的 CommVMInputV1 字符串。需另行将构建产物集成到独立实验镜像，脚本不会安装模块。仅在空闲、空白实验机上执行 `COMMVM_VERIFY_HAL=1 bash smoke.sh --run`。使用设备时钟截取 RouteProbe 启动后的日志。要求一次成功的 PCM prepare、两个 80 帧周期、tinyalsa 报告的缓冲 160 帧，同时 AudioFlinger 仅有一个活动输入且为 8 kHz / 160 帧。倍率 2、重复打开、缺失标记或其他输入同时存在均拒绝通过。标记不包含音频或群信息。

本机仅运行 python3 -B -m unittest test_runtime、表达式编译及补丁检查。未编译完整模块，未实测设备日志。即使运行判据通过仍需独立检查录音频谱。

### Linux 租机准备

本机 bash pack_hal.sh 仅打包 HEAD 的驱动生成器、恢复代码、测试与构建脚本。传输压缩包和校验文件后，在独立目录执行 sha256sum -c hal.tar.gz.sha256 再解压。Ubuntu 22.04 使用系统 Python、Git、Repo、clang++、file、binutils 及 AOSP 构建依赖。先检查实际数据卷配额、容器内存限制、可执行挂载和网络。清华镜像的 Repo 启动仓库可设置 REPO_URL=https://mirrors.tuna.tsinghua.edu.cn/git/git-repo 。不在系统盘同步。以下路径按实际数据盘替换。

    bash linux_stage.sh check /data/commvm
    bash linux_stage.sh probe /data/commvm
    bash linux_stage.sh sync /data/commvm
    bash linux_stage.sh build /data/commvm

check 仅做初筛，不能识别所有平台配额。56 GB 为本实验允许尝试的下限，60 GB 仍有内存不足风险。probe 先核对 Android 15 r1 goldfish 的提交和源码摘要。sync 首次检查空间并同步单仓库，复核后才同步完整树。断线后同目录重跑 sync，另行确认剩余空间。build 尝试 ARM64 手机产品和六路并行模块构建。仅在独立实验源码树执行，禁用其他并发构建。模块仍需后续镜像集成。

Mac 已核对清华镜像 manifest 标签、实际 goldfish 提交及补丁。未验证租机容器权限、Repo 全量同步、lunch、Soong 或设备加载。

### 离线区分 20 ms 与 40 ms 成分

在 tools/commvm 内运行。PY 为带 NumPy 的本机 Python，LIB 为本机受信任的 OpenCORE AMR-NB 动态库。仅在本地使用已知为 8 kHz 单声道 PCM16LE 的 raw/pcm 或每帧 27 字节、帧头 0x34 的 AMR-NB。解码临时目录自动清理，输出仅有序号和数值。

    "$PY" -B audit.py audio "$LIB" 参考.pcm 缓存.amr
    "$PY" -B -m unittest test_audit test_runtime
    python3 -B audit.py hal 模块.so 服务器打印的SHA256

按 160 个采样点切帧，分别在 0.2–0.8 秒及末尾约 0.6 秒计算奇偶帧差的一半并平均，保持全局奇偶相位。两段平均向量内积除以帧长后取非负平方根即 alternating_rms。完全相同的 20 ms 重复波形会抵消。similarity 为两段向量余弦，neighbor_rms 为 159 和 161 点对照。负内积会记为零，因此零值不能证明无噪声。语音或其他周期信号也可能有相同特征，不能用它独立验收。

| 本机历史样本 | 160 点 | 较大邻值 | 相似度 |
|---|---:|---:|---:|
| 缓存一 | .006359 | .000550 | .931 |
| 缓存二 | .008040 | .000266 | .628 |
| 缓存三 | .009409 | .000732 | .883 |

两份独立 PCM 的 160 点结果均低于 .000007，参考 PCM 为零。zero.amr 总 RMS .00000223，来源不明，不作小米实录证据。以上样本并非同次配对。支持存在 40 ms 周期成分，不能由此定位 HAL 或编码器。后续使用相同素材、相同路由，分开核对候选加载、连续录音、缓存及独立接收听感，复用历史 voice_lab 首尾和对齐筛查。禁止将静音或无输出判为修复。

hal 子命令只检查传输摘要、ELF 头与标记，不加载文件。下一步仍需独立镜像集成和 check_runtime.py 验证。无真实候选产物时只做合成头测试。

### API 35 原版模块和候选 ABI 初筛

独立 Python 环境安装 dissect.extfs==3.14 和 pyelftools==0.32。SDK_DIR 指向含 system.img 和 vendor.img 的原始 API 35 google_apis/arm64-v8a 目录。无需开模拟器。

    python -B image_abi.py "$SDK_DIR"
    python -B image_abi.py "$SDK_DIR" --candidate "$SO" "$SERVER_SHA256"
    python -B -m unittest test_image_abi

先核对整镜像摘要，再只读解析指定版本 GPT 中的 standalone vendor 和 super 内的线性 vendor。两处 /lib64/hw/android.hardware.audio@7.1-impl.ranchu.so 均为 285824 字节，SHA256 为 9c5be55ecdc4209f0c9f433b40efb5b62ac16e6626fb1f4af7c7193fd47e52ce，直接依赖 19 个。两处 /lib64/libtinyalsav2.so 也逐字节一致，均导出 pcm_get_buffer_size。无法仅凭相同内容判定实际运行时挂载哪份。

候选还须通过 audit.py 的摘要、头和标记检查，SONAME 与依赖集合不变、公开导出不缺失、新增强导入仅允许上述缓冲查询。符号按名称筛查，未验证版本、调用约定、链接器命名空间或镜像加载。真实编译产物仍待验证。工具不加载库、不写镜像、不操作 ADB。

### P3 离线 Rust PCM 发送端

输入为 8000 Hz、单声道、PCM16LE 原始字节。每次运行处理一段。每 160 个采样点输出 320 字节并刷新标准输出。接收端需读满 320 字节才算一帧。不会改变采样率或音量，不连接 Android、设备、群或网络。其他采样率需先做带限转换。只在 EOF 补齐最后不足一帧的整采样，半个采样报错，已发送的完整帧无法撤回。

    d=$(mktemp -d)
    rustc --edition=2021 -O --test pcm_feed.rs -o "$d/tests" && "$d/tests"
    rustc --edition=2021 -O pcm_feed.rs -o "$d/feed"
    python3 -B bench_feed.py "$d/feed" --seconds 60

--batch 立即输出完整帧。--paced 在收到首帧后预留 16 ms，覆盖 256 点批次与 160 点输出之间最多 12 ms 的理想供给缺口。单调时钟每 20 ms 调度；延迟较大时下一帧目标至少在本帧写完 10 ms 后。stalls 仅计写完比计划晚至少 20 ms 的帧。管道阻塞会产生背压，不承诺硬实时。Rust 使用固定大小帧缓冲，基准测试用 Python 保留完整模拟数据进行比对。native_maxrss 在 macOS 单位为字节，仅指子进程。首帧计时包含进程启动，从首块可用开始算。

四份本地 6 秒 PCM 经批处理逐字节相等。另一个 36080 点样本输出 226 帧，仅末尾补 80 个零采样。此阶段尚未接入 HAL，不能从管道测试推断电流声已消失。

本机单轮 60 秒 256 点定时输入，3000 帧逐字节匹配，stalls=0，接收间隔 11.29–32.52 ms，绝对间隔偏差 P99 为 4.71 ms。子进程 CPU 0.1041 秒、峰值 RSS 1900544 字节。首次进程启动到首帧 291.50 ms，三次重新运行 2 秒的首帧为 21.18、21.12、22.70 ms。另用提前启动 400 ms 的进程，首次写入 512 字节至读满一帧耗时 20.34、20.28、20.27 ms。首次慢的具体原因未分离。后续可在 TTS 合成时并行启动发送端，并测量 Android 端实际接收间隔。

### P4 资源基线和均衡预设

python3 -B resource_probe.py --samples 61 每秒读取一次 ps，默认要求只有一个 ARM64 模拟器，自动锁定第一次采样的 PID。可传 --pid 指定。输出 RSS MiB、CPU 百分比的中位数、最近秩 P95、峰值、末值减初值。2026-12-15 正式实例 60.06 秒 61 次采样，RSS 中位 1839.95 MiB、P95 1840.12、峰值 1840.17、首尾增 1.28 MiB。CPU 中位 8.70%、P95 11.40%、峰值 33.40%。未控制负载，RSS 不等于 vmmap 物理占用，不能据此判定泄漏或优化幅度。

仅在确认空闲的实验环境中设置 LAB 后运行以下命令。balanced 强制覆盖 RAM、lowram、GPU 和 Vulkan 四项，其他设置沿用 smoke.sh。未指定预设时保留旧配置。

    COMMVM_PRESET=balanced COMMVM_APP=1 COMMVM_POST_AUDIO=1 COMMVM_SAMPLES=61 bash smoke.sh --run

本轮只验证忙碌拦截、统计与进程身份，未重启正式实例。下一次用同样的 APP、POST_AUDIO 和 SAMPLES 参数，分别跑默认档和均衡档，对比来宾交换、应用存活、录音完整性及 Mac 资源分布。

### P5 离线回复队列

按 P3 方法编译 feed。在 Apple Silicon Mac 上运行以下命令，输出路径必须不存在，建议使用私有临时目录。

    python3 -B reply_queue.py "$d/feed" "$d/result.pcm" <<'JSON'
    {"agent":"A","turn_id":"1","role":"assistant","phase":"final_answer","text":"测试完成。"}
    JSON

上例的 JSON 和结束符执行时需顶格。仅接受手工准备的标准化 JSONL，读到 EOF 后开始处理，不读取真实聊天。每批最多 256 KiB、16 条有效回复，每条清理后最多 180 字符。按 agent 和 turn_id 批内去重，按输入顺序处理。简单 Markdown 清理不提供隐私过滤。使用系统 Tingting 合成文件，afconvert 转为 8 kHz 单声道 PCM16LE，峰值限制为 14000，首尾分别加 200/250 ms 静音。Rust batch 只补末帧，逐字节校验后输出单个私有文件，不覆盖已有路径。不会自动删除用户指定的输出。

python3 -B -m unittest test_reply_queue。实测两个来源、三条事件含一次重复，实际输出 179 和 152 帧，共 105920 字节。未测听感、实时流、晓晓、真实 Agent 适配、群路由或发射。接入前需保留来源和群映射，避免把不同目标的回复发送到同一群。

### P5 离线群路由回放

python3 -B routed_reply.py "$d/feed" bindings.json 新输出目录 < events.jsonl 。仅使用可信的模拟输入。绑定为二元数组列表，例如 [["Codex","A"],["Muse","B"]]，群名和 Agent 去除首尾空白并转小写后须一一对应。每行一个事件，例如

    {"kind":"channel","group":"Codex"}
    {"kind":"start","agent":"A","turn_id":"1","group":"Codex"}
    {"kind":"reply","agent":"A","turn_id":"1","role":"assistant","phase":"final_answer","text":"测试完成。"}

channel 只用于确认的群切换或失去群信息（group 为 null），不要用轮询心跳代替。每次事件清除未完成轮次，切回原群也不会复活旧请求。start 必须由可信入站适配器携带原始群与唯一轮次。仅同一批内去重。按回复到达时的状态回放历史，单条独立 PCM，routes.json 最后生成，含本机群映射，勿提交。离线实测两群输出 117 和 119 帧，跨群迟到的一条被丢弃。

本工具不接收真实 Agent 或 ADB 事件。回放文件不用于直接发射。真实接入需在合成完成和发送前再次检查 Router.current，失去群信息或切换时中止，且不能仅凭同名群授权。运行 python3 -B -m unittest test_routed_reply test_reply_queue。

### 双向语音设置

实验版侧栏「双向语音」默认关闭。保存到 App 同级 .ptt-runtime/reply-plan.json，使用客户端 id 映射完整群名，独立于入站关键词。将此文件作为 routed_reply.py 的第二个位置参数替代 bindings.json，离线批处理会读取开关、音色、语速、长度与绑定。旧数组参数仍供手工测试，不受 App 开关控制。该离线工具未连接真实聊天或发射，不能用于验证实时回传。macOS 需已安装对应中文声音。配置和输出仅留本机。

实验 App 另走 `PTTSettings.swift → ptt_android_live.py / ptt_telemic.py → live_reply.py`。客户端身份和正文摘要与实际按键、完整群名、指定聊天本轮输入及终态回复逐一核对。单独的开关与 UUID 存在 `clients.<id>.enabled` 和 `clients.<id>.chat`，回传总开关、已保存的持续授权和个别开关都须开启。旧单绑定只迁移 Codex；Antigravity 默认关闭，仅支持明确的单步无工具回复，无法验证时仅听写。不能把手工编辑 JSON 当成群测试授权。

Codex 的 `clients.codex.followActive` 默认为未启用，开启后使用提交瞬间的当前本地原生聊天，不要求修改旧 UUID；关闭则继续固定到指定 UUID。新 Swift 和 Python 须一起更新。Python 对真实来源按键发一次性挑战，App 取 [官方原生聊天深链](https://learn.chatgpt.com/docs/app/commands#deep-links) 并经 `REPLY_PREPARE:<挑战>:<UUID>` 获取已验证的文件起点，复核焦点、深链和草稿后才允许用 `OK:codex:<挑战>:<回车时刻毫秒>:<正文摘要>` 等待回传。旧无会话确认摘要不受理。严格区分新增原生 composer 根轮次和链接不可用／已取消；不读其他会话、不访问网络 API、不回传 Dot。剪贴板只在能保留普通文字、且本次复制没有被其他操作抢占时短暂使用。

项目根目录运行 `.ptt-runtime/venv/bin/python -B -m unittest discover -s tools/commvm -p 'test_*.py'` 做不发群回归。Swift 旧配置和重启测试：用 `xcrun swiftc -parse-as-library tools/CommVMReplyPlan.swift tools/commvm/test_reply_plan.swift -o "$TMPDIR/commvm-plan-test"` 编译并执行临时测试程序。另可用 `xcrun swiftc -parse-as-library tools/CommVMCodexReply.swift tools/commvm/test_codex_reply_wire.swift -o "$TMPDIR/commvm-chat-link-test"` 验证链接与私有临时剪贴板，不发真实键盘事件。如果本机多套 SDK 不匹配，按 `tools/build_ptt_settings.sh` 指定 SDK 和模块缓存。实机步骤和本地回录指标见 `docs/COMMVM-NEXT.md`，未授权前不得向群发射。

### 首次候选镜像试验

使用 image_abi.py 的 Python 环境执行 python -B stage_hal.py SDK目录 候选库 "$LAB/hal-stage.XXXXXX/images" 候选SHA256。父目录先用 mktemp -d "$LAB/hal-stage.XXXXXX" 创建，替换示例中的随机后缀。目标 images 必须不存在，仅限可克隆的 APFS。原始 SDK 摘要固定，候选长度 285816，末尾补 8 个零字节保留 ext4 文件长度，块 27 和 63 均为零空洞。独立 vendor 与 system 内 vendor 回读一致。候选原始摘要 69cf5e277b392358af3d8d467057fe9bd1ed40e726f54bb2eb0be0a77ce76e10，补齐后 b4bedc4f0cdc718667c15dbdff8e1b3ac79e36f9707dd99dd4f2b5153ca613dd。

空闲时设置 COMMVM_HAL_DIR 为上述 images 绝对路径，COMMVM_VERIFY_HAL=1 COMMVM_PRESET=balanced bash smoke.sh --run。只测空白实例。两次完整冷启动分别读完 16000 点耗时 2023、2161 ms，均为 8 kHz、最小 512 字节、活动 384 点、HAL 128 帧。配置指向副本，主音频接口加载，但访客摘要不可读，未见 CommVMInputV1，运行验收失败。不能由此推定修改无效或验证启动机制。下一步核对模拟器实际磁盘后端与构建产物的源代码对应关系，优先在自建调试镜像中从源头集成模块。未测试音质或发群。

### 修正实际磁盘选择，160 帧加载验证通过

此前 -system 和 -vendor 虽写进 hardware-qemu.ini，lsof 证实运行时打开原始 SDK 两张磁盘。旧 period5 试验也缺乏实际磁盘证据，不宜据此判断属性无效。新流程在每次实验目录克隆完整 SDK 图像目录，指定 image.sysdir.1 和 -sysdir，要求 lsof 同时看到两张副本。用户态摘要权限不足不再阻止探针。需 APFS 及 macOS lsof。

沿用上一节的 COMMVM_HAL_DIR 和 LAB，运行

    COMMVM_UNIT_PERIOD=1 COMMVM_VERIFY_HAL=1 COMMVM_PRESET=balanced bash smoke.sh --run

默认镜像 period_size_multiplier=2，新模块日志显示 2×160、buffer=320，AudioFlinger 160 帧，未通过严格检查。开启上述独立倍率开关只在本次新副本上设为 1，实际日志 CommVMInputV1 rate=8000 frames=160 periods=2 size=80 buffer=160，AudioFlinger 160，最小 640 字节、活动轨道 480 点，50×320 点耗时 2135 ms。16/48 kHz 最小缓冲仍为 1024/3072 字节。倍率为全局实验属性，可能同时影响输出和其他输入，不能直接用于生产。仅验证加载及几何参数，未验证小米客户端音质。后续需对照默认倍率、单倍率下的静音和语音。

### 2026-12-15 空白 AVD 音质对照

使用 COMMVM_PRESET=balanced COMMVM_QUALITY=1 bash smoke.sh --run 测原版。候选组额外设置上一节的 COMMVM_HAL_DIR、COMMVM_UNIT_PERIOD=1 和 COMMVM_VERIFY_HAL=1。需本地 Git 对象 6dc4371 的 check.py、clip_check.py、实验 runtime 的 venv、grpc_gen、OpenCORE、live-codec 和 36080 点 test.pcm。仅限单实例空白 AVD。通过本地双向 TLS gRPC 注入，确认无默认网络后才开始，禁止与 COMMVM_APP 同用。每组静音一次、晓晓三次，逐轮采集 6 秒 AAudio MIC 及同源 MediaCodec AMR-NB，300 帧模式 6，逐轮检查 40 ms 周期和首尾。临时音频不留存。

| HAL | 静音 MIC RMS | 静音 AMR RMS | 三次 AMR 包络相关 | 语音 AMR 交替 RMS 最大值 |
|---|---:|---:|---|---:|
| 160 帧 2×80 | .0000312 | .0000611 | .9905 / .9782 / .9667 | .0000020 |
| 128 帧原版 | .0000234 | .0000596 | .9939 / .9852 / .9984 | .0000000 |

八轮均通过，日志 xruns=0。原版同样未复现小米缓存的周期干扰，不能证明更换 HAL 修复了问题。包络相关不代表听感或字准确率。仅比较独立探针，下一步优先找小米本地录音或离线预览的同源数据，不能用模拟结果替代群回传验收。

### 离线联合检查周期干扰和局部语音错位

使用本地 NumPy 环境运行 python -B phase_link.py OpenCORE库 test.pcm 第二次缓存 第三次缓存 speech.raw 。先将两端各 15 个 320 点周期的平均波形相乘，找 64 点滑窗和最大的位置。再独立用中段每 8 点候选位置前后各 96 点波形比对原句。跨过 64 点后若原声近似连续（容差 4 点、两侧相关至少 .78、右侧比无插入解释高 .15 以上），每个 320 点块只保留最高分一次。跨块窗口可能重叠，不能视为独立统计。

两次历史有声缓存各 38 块投票。首尾估计相位分别 24、184 点，±24 点内 19、20 票，反相位置 2、1 票。最密集的 ±24 点窗口分别 34、29 票，按首个最大值中心计都偏 -16 点（约 -2 ms，并非精确物理时差）。干净 speech.raw 为零票。python -B -m unittest test_phase_link test_audit 覆盖三种已知插入相位、连续信号和仅叠加周期噪声。属于对历史样本的探索性拟合，不能证明实际读取长度、写入内容或具体代码归属。无新群发。安装包 resources.arsc 文字初查未发现明确试音入口，不排除动态界面。后续优先核对同轮客户端录音和缓存的时间关系，不能靠降噪替代连续性验收。

### AMR 故障对照

从本目录运行，LAB 为 voice-lab 路径。仅打印测量值，使用已有 OpenCORE 模式 6。对照缓存路径按第二、三轮顺序附加。

    d=$(mktemp -d)
    git show 6dc4371:tools/voice_lab/check.py > "$d/check.py"
    PYTHONPATH="$d" "$LAB/../venv/bin/python" -B fault_matrix.py "$LAB/.." 第二轮.amr 第三轮.amr

固定源 46080 点，开头静音 5120 点。seed 17、标准差 1600。连续、补零、重复尾段、每块不同随机尾段、相同随机尾段、仅叠加相同噪声的错位投票块数为 5/51/53/49/47/4。仅后两种交替 RMS 达 .0013315，其余显示为 0。历史缓存各 38 票，交替 RMS .0080401/.0094091。投票存在误报，输出时长不同，不作逐票归因。

调用 cases(source, seed, sigma) 固定尾段组复测，seed 17/29/41 与 sigma 1600/4800/8000 交叉九组。交替 RMS .0013315–.0047676，错位 25–52 票，峰位差 -96 至 -5 点。没有复现历史强度，不能据此确认尾段内容，或排除两个独立故障。下一步优先验证真实客户端的读写长度与时间关系，不按模拟尾段生成抵消音。七项单元测试通过。

### 同一录音会话的时长对照

使用 NumPy 环境运行 python -B session_clock.py OpenCORE库 input0 input1 同次缓存.amr 错配一.amr 错配二.amr。仅用于本地已知配对的固定快照格式。核对轨道、50 ms 时间戳及共享历史前缀。两次快照 Frames read 和 Server 各增 9216 点，队列快照均为零，不反映客户端每次读取长度。36 个能量窗按前后各 18 个划分，-40 dB 截底。分别假设每窗对应缓存 400 或 500 点，在 0–1500 ms 内只用前半段选偏移，再固定偏移评估后半段。

第二次历史发话，原速偏移 765 ms，前/后相关 .680/-.572；1.25 倍时长偏移 711 ms，.814/.911。错配第一、第三次缓存的 1.25 倍后段为 .015、.123。探索性扫描 360–540 点步长 4，前半段最高为 528 点，后半段仅 .524。支持该样本时间拉长，不能唯一识别倍率或证明客户端内部补位。历史样本此前已用于提出假设，非独立复现。下一次真实离线配对应同时保存录音轨道快照和对应 AMR，先固定比较两种时钟，避免继续在旧样本上调参。
