param(
    [Parameter(Mandatory)][string]$Bundle,
    [Parameter(Mandatory)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
$Bundle = (Resolve-Path -LiteralPath $Bundle).Path
if (Test-Path -LiteralPath $OutputDirectory) { throw 'OutputDirectory already exists' }
$roots = @('hm-core', 'hm-core.bin', 'lx04-mate-gateway', 'lx04-mate-gateway.bin',
    'silero_vad.onnx')
# Match the required release files verified by the ARMv7 OTA unpacker.
$required = $roots + @('web/index.html', 'kws/hm-kws', 'kws/run.sh', 'kws/kw.txt',
    'kws/libonnxruntime.so', 'kws/libsherpa-onnx-c-api.so', 'kws/model/tokens.txt',
    'kws/model/encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx',
    'kws/model/decoder-epoch-13-avg-2-chunk-16-left-64.onnx',
    'kws/model/joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx')
foreach ($name in $required) {
    $file = Get-Item -Force -LiteralPath (Join-Path $Bundle $name) -ErrorAction SilentlyContinue
    if (!$file -or $file.PSIsContainer -or $file.Length -eq 0) { throw "Missing or empty bundle file $name" }
}
# A running gateway writes these alongside kw.txt. Sign from the build output.
$kwsRuntimeFiles = 'kw.txt.bak', 'kw.tuning.json', 'kw.exit.json', 'kw.bundle.json'
foreach ($name in $kwsRuntimeFiles) {
    $path = Join-Path $Bundle "kws/$name"
    if ((Test-Path -LiteralPath $path) -or (Test-Path -LiteralPath "$path.tmp")) {
        throw "Bundle contains KWS runtime state ($name). Use the clean build output."
    }
}
$dual = Get-Item -LiteralPath (Join-Path $Bundle 'gateway-dual-kws') -ErrorAction SilentlyContinue
$spatial = Get-Item -LiteralPath (Join-Path $Bundle 'soft-reference.f32') -ErrorAction SilentlyContinue
if ($dual -and $spatial) { throw 'Choose either gateway-dual-kws or soft-reference.f32' }
if ($dual -and $dual.PSIsContainer) { throw 'gateway-dual-kws must be a file' }
if ($spatial -and ($spatial.PSIsContainer -or $spatial.Length -ne 2064)) {
    throw 'soft-reference.f32 must be a 2064-byte file'
}
$parallel = Get-Item -LiteralPath (Join-Path $Bundle 'kws/parallel-first-pass') -ErrorAction SilentlyContinue
if ($parallel -and ($parallel.PSIsContainer -or !$spatial)) {
    throw 'Parallel KWS requires a marker file and soft-reference.f32'
}
if ($dual -or $spatial) {
    foreach ($dependency in 'gateway-aec-gain', 'lx04-vpm-worker') {
        $file = Get-Item -LiteralPath (Join-Path $Bundle $dependency) -ErrorAction SilentlyContinue
        if (!$file -or $file.PSIsContainer -or $file.Length -eq 0) { throw "Dual KWS requires $dependency" }
    }
}
$optional = @('lx04-power-key', 'gateway-playback-gain', 'gateway-aec-gain', 'lx04-vpm-worker',
    'gateway-dual-kws', 'soft-reference.f32')
$items = $roots + @('web', 'kws') + @($optional | Where-Object { Test-Path -LiteralPath (Join-Path $Bundle $_) })
foreach ($name in $items) {
    $path = Join-Path $Bundle $name
    $members = @(Get-Item -Force -LiteralPath $path)
    if ($members[0].PSIsContainer) { $members += @(Get-ChildItem -Force -Recurse -LiteralPath $path) }
    foreach ($member in $members) {
        if ($member.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Linked bundle item $($member.Name)" }
    }
}
. "$PSScriptRoot/../web-assets.ps1"
Assert-MateWebAssets (Join-Path $Bundle 'web')
$out = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$archive = Join-Path $out 'lx04-mate.tar.gz'
tar --format=ustar -czf $archive -C $Bundle @items
if ($LASTEXITCODE -ne 0) { throw 'Could not create LX04 release archive' }
Write-Output $archive
