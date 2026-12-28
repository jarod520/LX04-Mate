# LX04 Mate

> 2026-12-28　[客厅现场与最新验证](docs/R25-tv-and-display.md) 已启用原厂聆听动画、底部问题与回答字幕。固定「你好小智」，首问窗口 9 秒，最多 5 次追问。在线 gate-r25 保持不变，电视误唤醒仍在改进。下方为历史记录。

> 2026-12-26 更新　最新开发交接与后续重点见 **[R25 交接](docs/R25-handoff.md)**。客厅 LX04 自 2026-12-23 19:57 CST 起运行分支版 **`gate-r25`**（`feat/r25-dual-anchor-and-latency` @ `5a32d46`：撤弱锚点 + `route2` 守卫 `0.20/0.20` + `VERIFIER_THREADS=1`，Core 未动、保留回滚）；`main` 仍为 R23b `c96b7ff`（未动）。
>
> 2026-12-21 更新　当时 LX04 现场试用版为 **R23b**，基础发行版为 field-followup-a10d6446。[R23b 交接](docs/R23b-handoff.md) · [开发验证](docs/R23b-validation.md) · [下一步计划](docs/R23b-plan.md)。下文更早的设备状态仅作历史记录。

Home Mate 的 LX04 单机移植。目标平台为 Android 8.1 / API 27 / ARMv7。Home Mate Core、音频网关与设备端处理都运行在音箱内。部署免 APK、免自建服务器。语音识别、对话与合成沿用上游源码和公网服务配置。整机共存验收覆盖原厂小爱唤醒和正常回答。

当前可复现 Core 构建基线、原生 AAudio 探针以及两麦与一路回声参考的测量。生产网关进入条件和实测数据见 [移植与验收清单](docs/移植与验收清单.md)。[开发目标与交接](docs/开发目标与交接.md) 记录接手后的验证顺序。

## 复现音频验证

在 Windows PowerShell 中，先安装 Android NDK r27c 和 Android Platform Tools。选择具备 root ADB 的 LX04。在设备安静且可以播放测试音时执行 `aec`。`input3` 只采集，`aec` 会播放约 10 秒测试音。探针输出统计数据，运行后清理其设备临时目录。

```powershell
git submodule update --init
./tools/audio-probe/build.ps1 -NdkPath 'C:/Android/android-ndk-r27c'
./tools/audio-probe/run.ps1 -AdbPath 'C:/Android/platform-tools/adb.exe' -Device '<ADB序列号>' -Mode input3
./tools/audio-probe/run.ps1 -AdbPath 'C:/Android/platform-tools/adb.exe' -Device '<ADB序列号>' -Mode aec
```

`near` 运行约 12 秒的近讲采样，`coexist` 在现场验证小爱时保持 30 秒共享采集。`cue` 在当前系统音量下播放约 2 秒的 440 Hz 测试音并同时采集三声道，用于和 `duplex3` 的低幅测试音对照。`alignment` 复测参考领先量。`output` 和 `duplex3` 分别复测扬声器路由和三声道同时收播。探针依赖的上游 Core 和网关源码通过子模块固定提交。两份上游源码及第三方组件的许可和署名随各自仓库提供。

## LX04 网关开发版

`gateway` 实现 LX04 的板级音频接口，运行上游固件网关的流式播放、停止和回执逻辑。Core 从固定的上游源码构建。LX04 首次唤醒提示音的适配以单独补丁应用到临时构建目录。启动参数为 `CORE_PORT STATE_DIR [KWS_DIR] [--aec | --aec-measure]`。第三个参数用于加载通过 `tools/kws/build.ps1` 构建的本地唤醒侧车。在设备上给侧车目录内的 `run.sh` 和 `hm-kws` 设置执行权限。

```powershell
./gateway/build.ps1 -NdkPath 'C:/Android/android-ndk-r27c' -MingwBin 'C:/llvm-mingw/bin'
```

构建脚本使用 ARMv7 Android API 27，在临时副本应用 Android `ioctl` ABI 与 LX04 双麦回声消除补丁。准备设备测试时，先用 `--audio-smoke` 检查输出开流、停播和自然结束。系统媒体音量由 Android 管理。LX04 网关首次启动且没有已保存的音量时，默认使用 127 档（0 dB），避免再叠加旧网关的默认衰减。已保存的网关音量和静音按原逻辑恢复。

`--aec` 启用 LX04 双麦回声消除。`--aec-measure` 同时把前 24 秒的两麦均值、处理结果和参考分别写为 `STATE_DIR/aec-measure/{pre,post,ref}.pcm`，格式均为 16 kHz 单声道 S16LE。默认关闭 AEC，待近讲和双讲定标。 实验环境变量 `LX04_AEC_GAIN` 可设为 `1`、`8`、`16`、`32` 或 `64`，缺省为 `1`。它只影响网关的 AEC 内部计算。

## 设备安装与版本回滚

使用 root ADB 安装三个 ARMv7 构建产物。`Core` 使用固定上游提交构建的 `hm-core`，`Gateway` 使用本仓库构建的 `lx04-mate-gateway`，`KwsDir` 使用 KWS 构建脚本输出的目录。安装脚本校验部署文件并发布到 `/data/adb/lx04-mate/releases/`。下方命令使用供现场验收的候选配置。先按「上游 Web 控制台」构建网页，再安装和启动。使用 `core/build.ps1` 的产物时，通过 `-SileroModel` 传入脚本输出的 `silero_vad.onnx`。安装脚本校验模型 SHA-256 和 Core 的 Silero 构建标记。模型随版本目录一起切换。已有的精简版仍沿用原安装方式。添加 `-ExperimentalPlaybackGain` 可为该发行版启用已完成现场听感测试的数字增益，固定系统媒体音量继续由用户控制。 添加 `-ExperimentalAecGain 32` 可为独立候选发行版启用 LX04 双麦 AEC。播放增益和 AEC 可分别选用，切换发行版时对应选项随发行版一起切换。

```powershell
./deploy/install.ps1 -AdbPath C:/Android/platform-tools/adb.exe -Device <ADB序列号> `
    -Release dev-1 -Core <hm-core路径> -Gateway <lx04-mate-gateway路径> -KwsDir <KWS目录> `
    -SileroModel <silero_vad.onnx路径> -WebDist <LX04 Web 构建输出路径> `
    -ExperimentalPlaybackGain -ExperimentalAecGain 32
adb -s <ADB序列号> shell /data/adb/lx04-mate/matectl activate dev-1
adb -s <ADB序列号> shell /data/adb/lx04-mate/matectl start
adb -s <ADB序列号> shell /data/adb/lx04-mate/matectl status
```

Core 管理端口为 `127.0.0.1:31889`，网关端口为 `127.0.0.1:31891`。使用临时 `adb forward` 配置上游公网 API。如需开机自启动，执行 `matectl enable-boot` 安装 LX04 Mate 的 Magisk 启动脚本。设备日志位于 `/data/adb/lx04-mate/core.log` 和 `/data/adb/lx04-mate/gateway.log`。就绪检查包括 Core 的 `/api/v0/status` 返回 HTTP 200，以及网关日志中的握手与 `sidecar ready`。Silero 版还应在 `/api/v0/mode` 的 `devices[].mic.vad.endpoint` 显示 `kind: silero`，并随采集递增推理帧数。

版本回滚按 `matectl stop`、`matectl activate 旧版本号`、`matectl start` 顺序操作。版本共用 `/data/adb/lx04-mate/data` 和 `gateway-state`，遇到跨 Core 数据结构版本的升级，先独立备份这两个目录。停用时依次执行 `matectl disable-boot` 和 `matectl stop`。
`matectl pin-xiaoai` 停止 Mate，并保存只使用原厂小爱的状态。已有自启钩子调用 `matectl start` 时会读取该状态。用 `matectl resume` 恢复 Mate。已运行的新版中键监听器会在双击时识别该状态并调用 `resume`。新版 LX04 网关识别到通过二级复核且未被回声保护标记的「切换小爱」后，由管理器保存停用状态。语音口播、实体中键和整机重启仍待现场联测。

需要可恢复地卸下整套 Mate 时，先停用自启并停止服务。确认 `/data/adb/service.d/lx04-mate.sh` 已移除后，可将 `/data/adb/lx04-mate` 改名为同一分区下的保留目录。恢复时将目录改回原名，用 `matectl status` 检查版本，再按原设置决定是否启动和启用自启。保留目录含云 API 凭据和对话数据，应保留原目录权限。该流程已在开发机验证，目录恢复后版本、停止状态和 XiaoNexus 四个 PID 与操作前一致。

## 上游 Web 控制台

从锁定的上游提交构建 LX04 控制台。将命令输出的 `dist` 路径作为 `-WebDist` 传给安装脚本，可与 Silero、播放增益及 AEC 选项一同打包。

```powershell
./core/build-web.ps1
```

设备页在 Silero 工作时显示模型的实际概率阈值与输入增益。页面上的 dBFS 起止阈值供能量检测及部分播报打断判断使用。

带控制台的发行版启动后，执行 `adb -s <ADB序列号> forward tcp:31889 tcp:31889`，在电脑浏览器打开 `http://127.0.0.1:31889/`。控制台静态资源和配置接口由 LX04 上的同一个 Core 提供。使用完毕后执行 `adb -s <ADB序列号> forward --remove tcp:31889`。

## 现场语音验收

客厅机已运行 Mate 时，按[安静对话延迟验收](docs/LX04-安静对话延迟验收.md)采集首问和追问的事件基线与现场听感。

对已发布的 Silero 版先运行 `-Preflight`。它检查本机唤醒、端点推理、媒体音量和上游 ASR、LLM、TTS 配置状态。输出只包含缺少配置的服务名。通过上游管理界面配置公网服务后，去掉 `-Preflight` 开始限时验收。看到 `READY` 再说唤醒词和问题。

```powershell
./tools/field/run.ps1 -AdbPath C:/Android/platform-tools/adb.exe -Device <ADB序列号> `
    -Release dev-1 -Preflight -RequireWeb
```

`-RequireWeb` 检查控制台首页及入口 JavaScript，未打包 Web 的发行版可省略此参数。`-Preflight` 读取云服务配置和目标设备实际生效的追问设置。使用 `-RequireFollowUp` 时，若追问关闭或次数为零，脚本会在 `READY` 前退出并恢复试验前的版本，按下文「连续对话」启用后再测。

验收过程中记录唤醒、起声、静音收尾、识别和播放事件。窗口结束后停止测试实例、恢复原先选定的版本、移除本次 ADB 转发，并复查 Android 媒体音量、Mate 持久化的数字音量与静音状态，以及 XiaoNexus 进程。Mate 或 Android 收到音量指令的窗口不能作为固定音量验收证据。

### 按角度复测唤醒

```powershell
./tools/field/run.ps1 -AdbPath $adb -Device $device `
    -Release field-aec32-web -Seconds 180 -WakeOnly
```

看到 `READY` 后，在同一距离、相近音量下分轮只说「你好高达」。每轮等设备回到 `idle` 再开始。建议先做正面，再做侧面，逐次记下角度和开口时间。最后单独记录一段原厂小爱的回答。脚本实时输出与唤醒有关的事件。`keyword_source` 记录本地关键词来源，`asr_wake_admitted` 记录云端兜底，`keyword_wake` 和 `kws_bare_wake_confirmed` 可用于确认本地唤醒进入对话。口播正文不会输出到测试终端。

三档对照使用隔离实例和实机回读参数。每次收到 `READY` 后，在提示的方向只说一次「你好高达」。正面和侧面使用同一距离，远讲记录距离。每档的电视和小爱播报对照使用同样的片段和窗口时长。

客厅设备已运行 Mate 时，可执行 `./tools/field/observe-wake.ps1 -AdbPath $adb -Device $device` 读取当前窗口的基线。口令测试后加 `-AfterSequence` 和 `-CoreEpoch`，填入基线返回的 `current_sequence` 和 `core_epoch`，读取该窗口的唤醒与提示音事件。脚本通过 ADB 转发读取日志，输出省略转写正文。

在开发机上可重复执行段中唤醒回归。脚本用 Node.js 和 ADB 将合成 PCM 与指定的 VAD 判定送入隔离 Core，核对 1,213 ms 前置语音触发拦截，以及较短语音段中同一口令被接受。现场声学表现由上面的实机收音流程验收。

```powershell
./tools/field/wake-guard-replay.ps1 -AdbPath $adb -Device $device -Release field-wake-latency
```

```powershell
./tools/field/kws-compare.ps1 -AdbPath $adb -Device $device `
    -Release field-living-room -Preset Standard -Condition Front -DistanceMeters 1 -Trials 5 -WindowSeconds 8
```

`-Preset` 可选 `Low`、`Standard`、`High`。`-Condition` 可选 `Front`、`Side`、`Far`、`Quiet`、`TV`、`XiaoAi`。脚本关闭测试实例的唤醒应答，逐窗输出实际时长、本地唤醒、二级复核失败候选与 ASR 兜底事件计数。正面、侧面和远讲可以用 `-DistanceMeters` 记录实测距离，用 `-Background TV` 或 `-Background XiaoAi` 在对应背景声下测试口播。油烟机对照使用 `-Background Fan`，电视与油烟机同时运行时使用 `-Background TVAndFan`。单独观察背景声误唤醒时，将 `Quiet`、`TV`、`XiaoAi`、`Fan` 或 `TVAndFan` 作为 `-Condition`，观察期间无 Mate 唤醒口令。汇总输出包含总窗口数、实际观测时长、命中窗口数及本地命中次数。逐窗也记录语音分段、转写结果状态和未唤醒而未受理的次数。口播对照可据此看到有语音分段的漏唤醒窗口。段中拦截另有计数，事件记录已有语音段时长和估算的口令前语音时长。记录只包含事件和数值。口播轮输出漏唤醒窗口数，背景声对照轮输出误唤醒窗口数。`keyword_stop` 单列，Core 重启或语音日志断档时该组退出。隔离实例无云服务凭据，这次流程用于本地唤醒标定。

## 检查播放参考轨

用短播探针播放 440 Hz 测试音并同步采集第三路回声参考时，可从 16 kHz 单声道 S16LE 的 `ref.pcm` 读取测试音出现和结束的位置。脚本按 10 ms 窗口测量 440 Hz 分量，以本轨峰值的 30% 为判定线，输出连续区间及其持续时间。用区间检查测试音内的断点，并和网关的 XRUN 计数对照。

```powershell
node ./tools/field/report-reference-tone.mjs <ref.pcm>
```
开发机已停止实装 Mate 时，可使用临时 Subsonic 测试音源回归音乐控制。`-HostAddress` 为开发机可访问的测试电脑局域网 IPv4 地址。脚本在 LX04 的临时目录复用现有云模型配置，仅为这一轮提供生成的测试音轨。默认检查暂停与续播，传入 `-Uninterrupted` 可播放同一条完整音轨作为对照。

```powershell
./tools/field/media-playback.ps1 -AdbPath $adb -Device $device `
  -HostAddress $hostIPv4 -Release field-wake-latency
```

可用 `-GatewayBinary` 指定本地新构建的 ARMv7 网关进行隔离测试。输出包含音频回执、AAudio 计数及实装状态核对结果。

## 中间键双击启停试验

使用 `./tools/power-key/build.ps1 -NdkPath <NDK路径>` 构建 ARMv7 原生监听器。安装发行版时通过 `-PowerKeyWatcher build/power-key/lx04-power-key` 将监听器随版部署。先选定该发行版，再临时开启按键测试窗口。

```powershell
./tools/field/power-key.ps1 -AdbPath $adb -Device $device
```

中间键两次按住时间各为 300 ms 以内，两次之间松开到按下的间隔为 350 ms 以内，第二次松开时执行 `matectl start` 或 `matectl stop`。Android 同时照常接收按键，长按由原厂处理。监听器在 Mate 主程序之外运行，Mate 停止后仍可在测试窗口内通过下一次双击启动。监听器退出后，Mate 保持最后一次切换的状态。现场脚本在首次双击后确认 KWS 和 Silero 就绪，再提示第二次双击。测试窗口结束后会清理监听器并停止 Mate。直接运行监听器时可用 `--observe` 仅打印手势识别结果。当前发行版需要显式运行监听器，开机常驻待端到端验收后接入。

## 连续对话

上游连续对话窗口默认关闭。需要一次唤醒后继续追问时，通过上游设置启用 `follow_window_enabled`。可复用管理端口的临时 ADB 转发，从 PowerShell 调用上游接口。

```powershell
$mode = 'http://127.0.0.1:31889/api/v0/mode' # 假设本地转发端口为 31889
Invoke-RestMethod $mode -Method Put -ContentType 'application/json' `
    -Body '{"follow_window_enabled":true}'
Invoke-RestMethod $mode | Select-Object follow_window_enabled,follow_window_ms
```

默认窗口为 9 秒。等 Home Mate 播报结束，在窗口内直接追问。LX04 当前是半双工，播报期间的语音打断另行验收。

## LX04 OTA 发布

LX04 设备端 OTA 使用 `jarod520/LX04-Mate` 的 GitHub Releases，并在发布时对 LX04 发行包签名。通用上游改动可以合入本项目，经过 LX04 构建和验收后随本仓库发行包交付。OTA 适配应验证发布源、签名、机型与 ABI，再按现有版本目录布局暂存和切换。启动健康检查失败时恢复原发行版。测试包 `lx04-ota-preview-1` 已通过开发机的 GitHub 下载和切换验收。常规发行需要正式签名公钥。

`deploy/ota` 提供签名清单生成和校验工具。清单包含 LX04 机型、Android ARMv7 ABI、单调递增的发布序号、GitHub 标签及压缩包大小和 SHA-256。工具从已签名的标签推导本仓库的发行包地址。以下命令适用于离线签名和测试公钥验签。

```powershell
cargo build --locked --manifest-path deploy/ota/Cargo.toml --target-dir build/ota
./build/ota/debug/lx04-ota pubkey <签名种子文件>
./build/ota/debug/lx04-ota sign <签名种子文件> <标签> <发布序号> lx04-mate.tar.gz manifest.json manifest.sig
./build/ota/debug/lx04-ota verify <公钥文件> <已安装序号> manifest.json manifest.sig lx04-mate.tar.gz
```

用 `./deploy/ota/pack.ps1 -Bundle <已验收的干净构建目录> -OutputDirectory <新目录>` 生成待签名归档。打包脚本会拒绝带有设备运行时词表备份或调参文件的目录。将 `lx04-mate.tar.gz`、`manifest.json` 和 `manifest.sig` 上传到同一 GitHub Release。签名种子存放在仓库之外。

首次通过 ADB 安装时，可添加 `-OtaBinary <ARMv7 lx04-ota> -OtaPublicKey <公钥文件>` 配置设备信任。安装器接受重复配置同一公钥，并拒绝覆盖不同公钥。配置完成后，设备可独立执行更新。

已有 LX04-Mate 的设备可以单独部署 OTA 运行工具和受信公钥，保留活动发行版、运行状态及自启配置。

```powershell
.\deploy\install.ps1 -AdbPath <adb.exe> -Device <IP:5555> -OtaOnly `
    -OtaBinary <ARMv7-lx04-ota> -OtaPublicKey <项目发布公钥>
```

```sh
/data/adb/lx04-mate/matectl ota-update <GitHub标签>
```

更新器从本仓库下载清单、签名和归档，复验后暂存并切换。切换时保存旧版本配置，等待 Core 通过本地 HTTP 检查、网关握手及 KWS 就绪。候选包暂存后，管理脚本按文件系统普通可用块检查 Mate 状态备份所需空间。空间不足时在停止当前服务前清理暂存目录并退出。空间检查按现有数据和网关状态的占用再留 64 KiB 给事务文件。候选启动失败会恢复旧版本和配置。启动时发现未完成的切换也会先恢复。原版处于停止状态时，候选版通过检查后回到停止状态。要单独检查已下载的归档，可使用 `lx04-ota stage`。要尝试切换已下载的签名包，可使用 `matectl ota-apply <下载目录>`。
