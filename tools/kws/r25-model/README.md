# Tail25 离线工具

需要 Python 3.11、NumPy 1.26、ONNX Runtime 1.17、现场同版本 encoder_nonstream_int8.onnx 和 C 编译器。数据与输出放在仓库外。不要提交音频、特征、个人标识或导出权重。

准备 UTF-8 CSV，表头为 file,end_sample,id,group,origin,label,condition。file 是相对清单的 16 kHz 单声道 WAV PCM16 或小端 .s16，end_sample 为复核窗结束采样位置（不含）。id 唯一，group 按说话人合并其所有场次和混音版本。origin 取 synthetic、human 或 background，label 为 0 或 1，condition 记录环境。手工核对标签，留出独立组。来源和环境只用于分项报告。

在本目录运行。以下为 PowerShell，$tmp 为已创建的仓库外路径，$cc 为 Windows LLVM-MinGW clang，$model 为编码器路径。只在临时副本移除 ARM 专用检测器引用。

~~~powershell
$src = '../field-r23b/source'
(Get-Content "$src/fbank.c" -Raw).Replace('#include "wake13.inc"','') | Set-Content "$tmp/fbank.c" -Encoding ascii
& $cc -O2 -shared -I $src "$tmp/fbank.c" -o "$tmp/fb.dll"
foreach ($v in 'base','early','late') {
    python extract_features.py "$tmp/$v.csv" "$tmp/fb.dll" $model "$tmp/$v.npz"
}
python train_tail_head.py "$tmp/base.npz"
$views = @("$tmp/base.npz","$tmp/early.npz","$tmp/late.npz")
python timing.py @views --export "$tmp/tail25_weights.h"
& $cc -O2 -shared -I $tmp tail25.c -o "$tmp/tail.dll"
python check_export.py "$tmp/tail.dll" @views
~~~

单位置验证只需 base。三位置实验限定合成集，除 end_sample 分别减、加 1280 外三份清单相同。train_tail_head.py 的报告中数组为通过条数、总条数。导出使用全量拟合，禁止将导出后的同集得分当作留出结果。详见[开发验证和计划](../../../docs/R25-tail25-offline.md)。
