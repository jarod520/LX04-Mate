param(
    [Parameter(Mandatory)][string]$Sherpa,
    [Parameter(Mandatory)][string]$Ndk,
    [Parameter(Mandatory)][string]$OrtHeaders,
    [Parameter(Mandatory)][string]$OrtLib,
    [Parameter(Mandatory)][string]$Build,
    [string]$Cmake='cmake',
    [string]$Ninja='ninja'
)
$ErrorActionPreference='Stop'
$head=git -C $Sherpa rev-parse HEAD
if($head -ne 'b68e69dd1a41dff6bcb8d31bf91dd3ba6b0dc568'){throw 'Requires Sherpa v1.12.15'}
$patch=Join-Path $PSScriptRoot 'replay.patch'
$dest=Join-Path $Sherpa 'sherpa-onnx/csrc/mate-replay.h'
if(Test-Path -LiteralPath $dest){throw 'Use a clean, separate checkout'}
git -C $Sherpa diff --quiet HEAD -- sherpa-onnx/csrc/keyword-spotter-transducer-impl.h
if($LASTEXITCODE){throw 'Upstream file already modified'}
git -C $Sherpa apply --ignore-space-change --unidiff-zero $patch
if($LASTEXITCODE){throw 'Patch failed'}
Copy-Item "$PSScriptRoot/mate-replay.h" $dest
Copy-Item "$PSScriptRoot/mate-margin.h" (Split-Path $dest)
$env:SHERPA_ONNXRUNTIME_INCLUDE_DIR=(Resolve-Path $OrtHeaders).Path.Replace('\','/')
$env:SHERPA_ONNXRUNTIME_LIB_DIR=(Resolve-Path $OrtLib).Path.Replace('\','/')
& $Cmake -S $Sherpa -B $Build -G Ninja "-DCMAKE_MAKE_PROGRAM=$((Get-Command $Ninja).Source)" `
  "-DCMAKE_TOOLCHAIN_FILE=$Ndk/build/cmake/android.toolchain.cmake" `
  -DANDROID_ABI=armeabi-v7a -DANDROID_PLATFORM=android-27 -DCMAKE_BUILD_TYPE=Release `
  -DBUILD_SHARED_LIBS=ON -DSHERPA_ONNX_ENABLE_PORTAUDIO=OFF `
  -DSHERPA_ONNX_ENABLE_WEBSOCKET=OFF -DSHERPA_ONNX_ENABLE_TTS=OFF `
  -DSHERPA_ONNX_ENABLE_SPEAKER_DIARIZATION=OFF -DSHERPA_ONNX_ENABLE_BINARY=OFF `
  -DSHERPA_ONNX_BUILD_C_API_EXAMPLES=OFF
if($LASTEXITCODE){throw 'Configure failed'}
& $Ninja -C $Build -j 6 sherpa-onnx-c-api
if($LASTEXITCODE){throw 'Build failed'}
