param(
    [Parameter(Mandatory)][string]$NdkPath,
    [string]$RustToolchain = 'stable-x86_64-pc-windows-gnu'
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath "$PSScriptRoot/../..").Path
$ndk = (Resolve-Path -LiteralPath $NdkPath).Path
$clang = Join-Path $ndk 'toolchains/llvm/prebuilt/windows-x86_64/bin/armv7a-linux-androideabi27-clang.cmd'
$build = Join-Path $root 'build/audio-probe'
$null = & "$PSScriptRoot/build.ps1" -NdkPath $ndk
$stage = (New-Item -ItemType Directory -Path (Join-Path $build ('aec-replay-' + [guid]::NewGuid().ToString('N')))).FullName
$firmware = Join-Path $stage 'crates/gateway/src/firmware'
$null = New-Item -ItemType Directory -Path $firmware
Copy-Item -LiteralPath "$root/upstream/home-mate-gateway-linux/crates/gateway/src/firmware/aec" -Destination $firmware -Recurse
Copy-Item -LiteralPath "$PSScriptRoot/aec-replay.rs" -Destination "$firmware/main.rs"
& git -C $stage init --quiet
if ($LASTEXITCODE -ne 0) { throw 'Replay staging Git initialization failed' }
& git -C $stage apply '--include=crates/gateway/src/firmware/aec/mod.rs' "$root/gateway/lx04-aec.patch"
if ($LASTEXITCODE -ne 0) { throw 'LX04 AEC patch failed' }
# This accessor exists only in the offline replay build.
@"

impl Pipeline {
    pub(super) fn replay_mic_frames(&self) -> (&[i16], &[i16]) {
        (&self.mic_frames[0], &self.mic_frames[1])
    }
}
"@ | Add-Content -LiteralPath "$firmware/aec/mod.rs" -Encoding utf8
$objects = foreach ($name in 'mdf','fftwrap','kiss_fft','kiss_fftr') { '-C'; "link-arg=$build/$name.o" }
$binary = Join-Path $build 'aec-replay'
& rustup run $RustToolchain rustc --edition=2021 --target=armv7-linux-androideabi -O -C strip=symbols -C "linker=$clang" @objects -l m "$firmware/main.rs" -o $binary
if ($LASTEXITCODE -ne 0) { throw 'ARMv7 AEC replay build failed' }
Write-Output $binary
