param(
    [Parameter(Mandatory)][string]$NdkPath,
    [Parameter(Mandatory)][string]$MingwBin,
    [string]$RustToolchain = 'stable-x86_64-pc-windows-gnu',
    [string]$TargetDir
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath "$PSScriptRoot/..").Path
$manifest = "$repo/upstream/home-mate/Cargo.toml"
$ndk = (Resolve-Path -LiteralPath $NdkPath).Path
$mingw = (Resolve-Path -LiteralPath $MingwBin).Path
$bin = "$ndk/toolchains/llvm/prebuilt/windows-x86_64/bin"
$sysroot = & rustc "+$RustToolchain" --print sysroot
if ($LASTEXITCODE -ne 0) { throw 'Rust sysroot lookup failed' }
$vars = @{
    CARGO_TARGET_ARMV7_LINUX_ANDROIDEABI_LINKER = "$bin/armv7a-linux-androideabi27-clang.cmd"
    CC_armv7_linux_androideabi = "$bin/armv7a-linux-androideabi27-clang.cmd"
    AR_armv7_linux_androideabi = "$bin/llvm-ar.exe"
    CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER = "$mingw/x86_64-w64-mingw32-clang.exe"
    LIBRARY_PATH = "$sysroot/lib/rustlib/x86_64-pc-windows-gnu/lib/self-contained"
    Path = "$sysroot/bin;$mingw;$env:Path"
}
$previous = @{}
try {
    foreach ($name in $vars.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $vars[$name], 'Process')
    }
    $out = if ($TargetDir) { [IO.Path]::GetFullPath($TargetDir, (Get-Location).Path) } else { "$repo/build/core" }
    & rustup run $RustToolchain cargo build --locked --manifest-path $manifest --target-dir $out --target armv7-linux-androideabi --release -p hm-core --features silero-vad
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
}
