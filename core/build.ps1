param(
    [Parameter(Mandatory)][string]$NdkPath,
    [Parameter(Mandatory)][string]$MingwBin,
    [string]$RustToolchain = 'stable-x86_64-pc-windows-gnu',
    [string]$TargetDir
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath "$PSScriptRoot/..").Path
$source = "$repo/upstream/home-mate"
$ndk = (Resolve-Path -LiteralPath $NdkPath).Path
$mingw = (Resolve-Path -LiteralPath $MingwBin).Path
$bin = "$ndk/toolchains/llvm/prebuilt/windows-x86_64/bin"
$sysroot = & rustc "+$RustToolchain" --print sysroot
if ($LASTEXITCODE -ne 0) { throw 'Rust sysroot lookup failed' }
$upstreamId = git -C $source rev-parse --short=12 HEAD
if ($LASTEXITCODE -ne 0) { throw 'Core version lookup failed' }
$patch = "$PSScriptRoot/lx04-wake-cue.patch"
$levelPatch = "$PSScriptRoot/lx04-wake-level.patch"
$reloadPatch = "$PSScriptRoot/lx04-kws-reload.patch"
$asrTimingPatch = "$PSScriptRoot/lx04-asr-timing.patch"
$endpointTimingPatch = "$PSScriptRoot/lx04-endpoint-timing.patch"
# Hash the ordered patch digests into one id that fits the upstream 64-byte marker.
$patchDigests = foreach ($file in @($patch, $levelPatch, $reloadPatch, $asrTimingPatch, $endpointTimingPatch)) {
    (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
}
$sha = [System.Security.Cryptography.SHA256]::Create()
try {
    $bytes = [Text.Encoding]::ASCII.GetBytes($patchDigests -join ':')
    $patchId = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '').Substring(0, 16).ToLowerInvariant()
} finally {
    $sha.Dispose()
}
$buildId = "$upstreamId-lx04-$patchId"
$vars = @{
    CARGO_TARGET_ARMV7_LINUX_ANDROIDEABI_LINKER = "$bin/armv7a-linux-androideabi27-clang.cmd"
    CC_armv7_linux_androideabi = "$bin/armv7a-linux-androideabi27-clang.cmd"
    AR_armv7_linux_androideabi = "$bin/llvm-ar.exe"
    CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER = "$mingw/x86_64-w64-mingw32-clang.exe"
    LIBRARY_PATH = "$sysroot/lib/rustlib/x86_64-pc-windows-gnu/lib/self-contained"
    HM_CORE_BUILD = $buildId
    Path = "$sysroot/bin;$mingw;$env:Path"
}
$previous = @{}
$stageRoot = "$repo/build/core-stage"
$stage = Join-Path $stageRoot ([guid]::NewGuid().ToString("n"))
New-Item -ItemType Directory -Force $stage | Out-Null
try {
    foreach ($name in $vars.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $vars[$name], 'Process')
    }
    $out = if ($TargetDir) { [IO.Path]::GetFullPath($TargetDir, (Get-Location).Path) } else { "$repo/build/core" }
    $archive = "$stage/source.tar"
    git -C $source archive --format=tar --output=$archive HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Could not stage pinned Core sources' }
    tar -xf $archive -C $stage
    if ($LASTEXITCODE -ne 0) { throw 'Could not extract Core sources' }
    git -C $stage init --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Could not initialize Core build directory' }
    git -C $stage apply $patch
    if ($LASTEXITCODE -ne 0) { throw 'LX04 wake cue patch does not apply' }
    git -C $stage apply $levelPatch
    if ($LASTEXITCODE -ne 0) { throw 'LX04 wake level patch does not apply' }
    git -C $stage apply $reloadPatch
    if ($LASTEXITCODE -ne 0) { throw 'LX04 KWS reload patch does not apply' }
    git -C $stage apply $asrTimingPatch
    if ($LASTEXITCODE -ne 0) { throw 'LX04 ASR timing patch does not apply' }
    git -C $stage apply $endpointTimingPatch
    if ($LASTEXITCODE -ne 0) { throw 'LX04 endpoint timing patch does not apply' }
    & rustup run $RustToolchain cargo build --locked --manifest-path "$stage/Cargo.toml" --target-dir $out --target armv7-linux-androideabi --release -p hm-core --features silero-vad
    if ($LASTEXITCODE -ne 0) { throw 'LX04 Core build failed' }
    $model = "$out/silero_vad.onnx"
    $modelHash = '9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6'
    if (!(Test-Path -LiteralPath $model) -or (Get-FileHash -LiteralPath $model).Hash -ne $modelHash) {
        $download = "$model.download"
        try {
            Invoke-WebRequest 'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx' -OutFile $download
            if ((Get-FileHash -LiteralPath $download).Hash -ne $modelHash) { throw 'Silero model hash mismatch' }
            Move-Item -LiteralPath $download -Destination $model -Force
        } finally {
            if (Test-Path -LiteralPath $download) { Remove-Item -LiteralPath $download }
        }
    }
    Write-Output "$out/armv7-linux-androideabi/release/hm-core"
    Write-Output $model
} finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
    $resolved = (Resolve-Path -LiteralPath $stage).Path
    $resolvedRoot = (Resolve-Path -LiteralPath $stageRoot).Path
    if ([IO.Path]::GetDirectoryName($resolved) -ne $resolvedRoot) { throw 'Unexpected Core build staging directory' }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
