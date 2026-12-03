param(
    [Parameter(Mandatory)][string]$NdkPath,
    [string]$RustToolchain = 'stable-x86_64-pc-windows-gnu',
    [string]$MingwBin,
    [switch]$BuildKwsTests
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath "$PSScriptRoot/..").Path
$ndk = (Resolve-Path -LiteralPath $NdkPath).Path
$bin = Join-Path $ndk 'toolchains/llvm/prebuilt/windows-x86_64/bin'
$env:CARGO_TARGET_ARMV7_LINUX_ANDROIDEABI_LINKER = "$bin/armv7a-linux-androideabi27-clang.cmd"
$env:CC_armv7_linux_androideabi = $env:CARGO_TARGET_ARMV7_LINUX_ANDROIDEABI_LINKER
$env:AR_armv7_linux_androideabi = "$bin/llvm-ar.exe"
if ($MingwBin) {
    $mingw = (Resolve-Path -LiteralPath $MingwBin).Path
    $sysroot = & rustc "+$RustToolchain" --print sysroot
    if ($LASTEXITCODE -ne 0) { throw 'Rust sysroot lookup failed' }
    $env:CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER = "$mingw/x86_64-w64-mingw32-clang.exe"
    $env:LIBRARY_PATH = "$sysroot/lib/rustlib/x86_64-pc-windows-gnu/lib/self-contained"
    $env:Path = "$sysroot/bin;$mingw;$env:Path"
}
$source = "$repo/upstream/home-mate-gateway-linux"
if (!(Test-Path -LiteralPath "$source/speexdsp/src/mdf.c")) { throw 'Initialize the upstream submodules first' }
$stage = Join-Path "$repo/build/gateway" ([guid]::NewGuid().ToString('n'))
$upstream = "$stage/upstream/home-mate-gateway-linux"
$adapter = "$stage/gateway"
New-Item -ItemType Directory -Force $upstream,$adapter | Out-Null
try {
    Copy-Item -LiteralPath "$source/Cargo.toml","$source/LICENSE","$source/crates","$source/speexdsp" -Destination $upstream -Recurse
    Copy-Item -LiteralPath "$PSScriptRoot/Cargo.toml","$PSScriptRoot/Cargo.lock","$PSScriptRoot/src" -Destination $adapter -Recurse
    & git -C $upstream init --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Build staging Git initialization failed' }
    & git -C $upstream apply "$PSScriptRoot/android-ioctl.patch" "$PSScriptRoot/lx04-aec.patch" "$PSScriptRoot/lx04-volume.patch" "$PSScriptRoot/lx04-eq.patch" "$PSScriptRoot/lx04-voice-pin.patch"
    if ($LASTEXITCODE -ne 0) { throw 'Android compatibility patch failed' }
    & git -C $upstream apply "$PSScriptRoot/lx04-uplink-trace.patch" "$PSScriptRoot/lx04-vpm.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 uplink trace patch failed' }
    & git -C $upstream apply --ignore-space-change "$PSScriptRoot/lx04-dual-kws.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 dual wake input patch failed' }
    & git -C $upstream apply --ignore-space-change "$PSScriptRoot/lx04-dual-kws-reload.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 dual wake reload patch failed' }
    & git -C $upstream apply --ignore-space-change "$PSScriptRoot/lx04-spatial-kws.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 spatial wake input patch failed' }
    & git -C $upstream apply --ignore-space-change "$PSScriptRoot/lx04-paired-kws.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 paired wake input patch failed' }
    & git -C $upstream apply --ignore-space-change "$PSScriptRoot/lx04-parallel-kws.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 parallel keyword spotter patch failed' }
    & git -C $upstream apply --ignore-space-change "$PSScriptRoot/lx04-kws-guard-test.patch"
    if ($LASTEXITCODE -ne 0) { throw 'LX04 keyword playback guard regression patch failed' }
    $buildId = & git -C $source rev-parse --short=12 HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Gateway version lookup failed' }
    $previousBuildId = $env:HM_FIRMWARE_BUILD
    $env:HM_FIRMWARE_BUILD = "$buildId-lx04"
    if ($BuildKwsTests) {
        New-Item -ItemType Directory -Force "$upstream/docs/fixtures" | Out-Null
        Copy-Item -LiteralPath "$source/docs/fixtures/northbound-status-v1.json" -Destination "$upstream/docs/fixtures"
        $output = & rustup run $RustToolchain cargo test --manifest-path "$upstream/Cargo.toml" --target-dir "$repo/build/gateway/target" --target armv7-linux-androideabi --release --lib --no-default-features --no-run -p home-mate-device-gateway --message-format=json
        if ($LASTEXITCODE -ne 0) { throw 'Gateway test build failed' }
        $testArtifact = @($output | ConvertFrom-Json | Where-Object { $_.reason -eq 'compiler-artifact' -and $_.profile.test -and $_.executable })
        if ($testArtifact.Count -ne 1) { throw 'Expected one gateway test executable' }
        Write-Output $testArtifact[0].executable
        return
    }
    & rustup run $RustToolchain cargo build --locked --manifest-path "$adapter/Cargo.toml" --target-dir "$repo/build/gateway/target" --target armv7-linux-androideabi --release
    if ($LASTEXITCODE -ne 0) { throw 'Gateway build failed' }
    Write-Output "$repo/build/gateway/target/armv7-linux-androideabi/release/lx04-mate-gateway"
} finally {
    $env:HM_FIRMWARE_BUILD = $previousBuildId
    $resolved = (Resolve-Path -LiteralPath $stage).Path
    $buildRoot = (Resolve-Path -LiteralPath "$repo/build/gateway").Path
    if ([IO.Path]::GetDirectoryName($resolved) -ne $buildRoot) { throw 'Unexpected build staging directory' }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
