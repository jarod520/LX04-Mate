# LX04 Mate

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

`gateway` 实现 LX04 的板级音频接口，运行上游固件网关的流式播放、停止和回执逻辑。Core 继续使用固定的上游源码。启动参数为 `CORE_PORT STATE_DIR [KWS_DIR] [--aec | --aec-measure]`。第三个参数用于加载通过 `tools/kws/build.ps1` 构建的本地唤醒侧车。在设备上给侧车目录内的 `run.sh` 和 `hm-kws` 设置执行权限。

```powershell
./gateway/build.ps1 -NdkPath 'C:/Android/android-ndk-r27c' -MingwBin 'C:/llvm-mingw/bin'
```

构建脚本使用 ARMv7 Android API 27，在临时副本应用 Android `ioctl` ABI 与 LX04 双麦回声消除补丁。准备设备测试时，先用 `--audio-smoke` 检查输出开流、停播和自然结束。系统媒体音量由 Android 管理。

`--aec` 启用 LX04 双麦回声消除。`--aec-measure` 同时把前 24 秒的两麦均值、处理结果和参考分别写为 `STATE_DIR/aec-measure/{pre,post,ref}.pcm`，格式均为 16 kHz 单声道 S16LE。默认关闭 AEC，待近讲和双讲定标。
