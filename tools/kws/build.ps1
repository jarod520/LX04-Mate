param(
    [Parameter(Mandatory)][string]$NdkPath,
    [Parameter(Mandatory)][string]$SherpaArchive,
    [Parameter(Mandatory)][string]$ModelArchive,
    [switch]$ExperimentalPairedInput,
    [switch]$ParallelFirstPass,
    [switch]$CompactReview
)
$ErrorActionPreference = 'Stop'
if ($CompactReview -and !$ParallelFirstPass) { throw 'CompactReview requires ParallelFirstPass' }
$repo = (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path
$ndk = (Resolve-Path -LiteralPath $NdkPath).Path
$clang = "$ndk/toolchains/llvm/prebuilt/windows-x86_64/bin/armv7a-linux-androideabi27-clang.cmd"
$driver = "$repo/upstream/home-mate-gateway-linux/kws/driver.c"
$sherpa = (Resolve-Path -LiteralPath $SherpaArchive).Path
$model = (Resolve-Path -LiteralPath $ModelArchive).Path
if (!(Test-Path -LiteralPath $driver)) { throw 'Initialize the upstream submodules first' }
if ((Get-FileHash -LiteralPath $sherpa).Hash -ne '76C9568DE88CA98FFEBA4B44DD3D03595FD4272391490E8226E675585292CA90') { throw 'Sherpa Android v1.12.15 archive hash mismatch' }
if ((Get-FileHash -LiteralPath $model).Hash -ne '68447F4FBC67E70EEE3A93961F36E81E98F47AEF73CE7E7CA00885C6CD3616A6') { throw 'Keyword model archive hash mismatch' }
$relativeOut = "build/kws/$([guid]::NewGuid().ToString('n'))"
$out = Join-Path $repo $relativeOut
New-Item -ItemType Directory -Path "$out/model" -Force | Out-Null
$libs = './jniLibs/armeabi-v7a'
& tar -xf $sherpa -C $out --strip-components 3 "$libs/libonnxruntime.so" "$libs/libsherpa-onnx-c-api.so"
if ($LASTEXITCODE -ne 0) { throw 'Cannot extract ARMv7 Android runtime' }
$modelDir = 'sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20'
$names = 'tokens.txt','encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx','decoder-epoch-13-avg-2-chunk-16-left-64.onnx','joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx'
$modelFiles = foreach ($name in $names) { "$modelDir/$name" }
& tar -xf $model -C "$out/model" --strip-components 1 @modelFiles
if ($LASTEXITCODE -ne 0) { throw 'Cannot extract keyword model' }
# Patch a temporary copy so the upstream checkout stays at its pinned revision.
$stagedDriver = "$out/driver.c"
Copy-Item -LiteralPath $driver -Destination $stagedDriver
try {
    & git -C $repo apply --no-index "--directory=$relativeOut" "$PSScriptRoot/lx04-l2-timing.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 keyword spotter timing patch does not apply' }
    & git -C $repo apply --no-index --ignore-space-change "--directory=$relativeOut" "$PSScriptRoot/lx04-async-review.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 asynchronous keyword review patch does not apply' }
    & git -C $repo apply --no-index --ignore-space-change "--directory=$relativeOut" "$PSScriptRoot/lx04-contrast.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 competing keyword patch does not apply' }
    if ($ExperimentalPairedInput -or $ParallelFirstPass) {
        & git -C $repo apply --no-index --ignore-space-change "--directory=$relativeOut" "$PSScriptRoot/lx04-paired-input.patch"
        if ($LASTEXITCODE -ne 0) { throw 'LX04 paired keyword input patch does not apply' }
    }
    if ($ParallelFirstPass) {
        foreach ($patch in 'kws-live-stage-timings.patch', 'kws-two-stream-batch.patch', 'kws-two-stream-parallel.patch') {
            & git -C $repo apply --no-index --ignore-space-change "--directory=$relativeOut" "$PSScriptRoot/../audio-probe/$patch"
            if ($LASTEXITCODE -ne 0) { throw "LX04 parallel keyword decoder patch failed: $patch" }
        }
        New-Item -ItemType File -Path "$out/parallel-first-pass" | Out-Null
    }
    if ($CompactReview) {
        & git -C $repo apply --no-index --ignore-space-change "--directory=$relativeOut" "$PSScriptRoot/lx04-compact-review.patch"
        if ($LASTEXITCODE -ne 0) { throw 'LX04 compact keyword review patch does not apply' }
    }
    & $clang -O2 -Wall -Wextra -Werror -pthread '-I' (Split-Path -Parent $driver) $stagedDriver "-L$out" -lsherpa-onnx-c-api -o "$out/hm-kws"
    if ($LASTEXITCODE -ne 0) { throw 'Keyword spotter build failed' }
} finally {
    Remove-Item -LiteralPath $stagedDriver
}
Copy-Item -LiteralPath "$PSScriptRoot/run.sh" -Destination "$out/run.sh"
Copy-Item -LiteralPath "$repo/upstream/home-mate-gateway-linux/deploy/dot2d/kws/kw.txt" -Destination "$out/kw.txt"
Write-Output $out
