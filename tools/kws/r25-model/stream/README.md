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
