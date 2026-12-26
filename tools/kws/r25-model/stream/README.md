# R25 编码复用实验 · 仅供隔离回放

[实测、限制与下一步](../../../../docs/R25-stream-replay.md)。该补丁只增加诊断输出，不参与唤醒决策。严禁将这个实验脚本指向家庭采音流。传入 16 kHz 单声道小端 PCM16 合成样本。

## 构建

- 使用单独的 [sherpa-onnx v1.12.15](https://github.com/k2-fsa/sherpa-onnx/tree/b68e69dd1a41dff6bcb8d31bf91dd3ba6b0dc568) 源码。build.ps1 会核对提交并在此副本应用 replay.patch，复制 mate-replay.h。重试配置时可在已打补丁的副本直接运行脚本中 CMake 和 Ninja 部分。
- 本机依赖为 NDK r27c，CMake 3.31.6，Ninja 1.11.1，PowerShell 7，Git for Windows 的 usr/bin 需在 PATH 中以提供 sed。首次构建依赖联网。用 ONNX Runtime 1.17.1 的 onnxruntime_c_api.h、onnxruntime_cxx_api.h、onnxruntime_cxx_inline.h、onnxruntime_float16.h 和 nnapi_provider_factory.h，放在同一个头文件目录。动态库目录含现有 ARMv7 libonnxruntime.so。
- 执行 ./build.ps1 -Sherpa $Sherpa -Ndk $Ndk -OrtHeaders $Headers -OrtLib $LibDir -Build $Build -Cmake $Cmake -Ninja $Ninja。用 NDK llvm-strip 对构建输出 lib/libsherpa-onnx-c-api.so 生成体积更小的临时副本。不要替换现场库。

## 设备对照

设备临时目录放置 stream.sh、临时同名动态库及 15 秒合成输入 short.s16。脚本依赖 LX04 现有 R25 的 kws 目录、epoch 13 模型、mate-r1/kw.txt 和 hm-kws.real。设 K 为现有 kws 的绝对路径。仅通过本次子进程的 LD_LIBRARY_PATH 选择库。日志保存在测试目录。

~~~sh
sh stream.sh "$K" base <short.s16 >base.log 2>&1
sh stream.sh "$K" compare <short.s16 >compare.log 2>&1
sh stream.sh "$K" probe '2050 2370 7170 7490 11650 11970' <short.s16 >probe.log 2>&1
~~~

拉回三份日志，执行 python verify.py base.log compare.log probe.log。这个检查只针对指定合成输入。原始输入不入库，使用其他音频时需另行定义期望事件。检查成功后清理临时目录。

## PC 对照

在上一级目录使用 python continuous.py MODEL_DIR FBANK_DLL short.s16 anchors.csv。CSV 列名为 origin,fed_ms，合成样本每行 origin 为 synthetic，三处定位点为 2000、7200、11680。输出每处定位前后两个分块的分值。复用上一级说明中的模型和滤波器。

设备和 PC 使用相同的模型文件，量化、特征处理和流状态可能不同。设备按单流解码块计时。首块名义输入时域到 450 ms，之后每 320 ms 一块。日志列依次为请求时刻、实际分块时刻、目标路径分、相对小陈分差、准备耗时、联合网络耗时及总额外耗时，单位毫秒。此时序不包含音频到达、排队、主识别、Core 或播报。必须用预先排好序的时间表，尚未接通实时触发。

## 分块尾音诊断

见[评测与交接](../../../../docs/R25-margin-shadow.md)。仅限本地隔离回放，无需连接 Core、麦克风或播报。家庭切片和派生数据不得入库。

1. 进入上一级 r25-model。运行 `python stream_margin.py MODEL_DIR FBANK_DLL margin.bin`，使用上文对应的 epoch 13 原始模型，导出 25648 字节参数。可选 `python stream_features.py MODEL_DIR FBANK_DLL manifest.csv views.npz`，再在导出命令加 `--views views.npz` 对照 PC。CSV 需有 file,id,origin,group,label,fed_ms，文件相对 CSV，origin 为 synthetic 或 background，标签为 0 或 1，背景只允许 0。每条音频按连续流处理，保留定位点后至少一秒。
2. 按上文重建动态库。把库、margin.bin、stream.sh 放在独立临时目录，在该目录执行 `sh stream.sh "$K" margin '2050 2370' <short.s16 >margin.log 2>&1`。日志依次为请求毫秒、实际分块毫秒、目标分、分差、打分耗时毫秒。
3. 将 tools/kws/field-r23b/source 复制到独立构建目录，放入 shadow25.h。在副本中运行 `git apply --unidiff-zero --ignore-space-change /absolute/path/shadow25.patch`，随后 `./build.ps1 -Compiler $ArmClang -OutFile ./gate-shadow`。将产物推到同一临时目录并 chmod 700。复制 R25 启动参数到独立脚本，仅替换 gate 可执行路径，保留原模型和工作目录。在 exec 之前设置 LD_LIBRARY_PATH 最前项为临时目录，MATE_MARGIN_FILE 指向该目录 margin.bin 的绝对路径，清除 MATE_REPLAY_MS 和 MATE_MARGIN_FD。禁止覆盖在线脚本或切换服务。
4. 将标准输出和错误合并到一个新日志，等 ready 后再以 16 kHz 单声道 s16le 送入标准输入，末尾补足静音，计入预期样本数。运行 `python shadow_coverage.py LOG EXPECTED_SAMPLES`。检查完整输入、复核计数、原决策与分块配对。最后一列是事后查到的分数，不能当作决策时已收到。EOF 只证明 gate 输入完整，未证明下游解码到末尾。用 `python test_shadow.py` 做解析回归。
5. 需要在 PC 重新定位时，将 arm_neon_host.h 复制为独立 include 目录的 arm_neon.h。用 Windows x64 llvm-mingw clang 执行 `clang -O3 -ffp-contract=off -I INC -shared SOURCE/fbank.c -o hop.dll`。从上级运行 `python align_candidate.py hop.dll clip.s16 RMS PEAK`，分别给出 5 位和 2 位小数。若已知采样网格可传 --stride 和 --phase 加速。匹配不唯一或复核头不能复现时，不作为精确标签。
