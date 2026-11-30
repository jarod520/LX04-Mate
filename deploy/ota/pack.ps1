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
$optional = @('lx04-power-key', 'gateway-playback-gain', 'gateway-aec-gain')
$items = $roots + @('web', 'kws') + @($optional | Where-Object { Test-Path -LiteralPath (Join-Path $Bundle $_) })
foreach ($name in $items) {
    $path = Join-Path $Bundle $name
    $members = @(Get-Item -Force -LiteralPath $path)
    if ($members[0].PSIsContainer) { $members += @(Get-ChildItem -Force -Recurse -LiteralPath $path) }
    foreach ($member in $members) {
        if ($member.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Linked bundle item $($member.Name)" }
    }
}
$index = [IO.File]::ReadAllText((Join-Path $Bundle 'web/index.html'))
$assetReferences = [regex]::Matches($index, '(?i)\b(?:src|href)\s*=\s*["''](?<path>/assets/[A-Za-z0-9._/-]+)["'']')
$hasScript = $false
foreach ($reference in $assetReferences) {
    $relative = $reference.Groups['path'].Value.TrimStart('/')
    if ($relative.Split('/') -match '^(?:\.|\.\.|)$') { throw "Invalid Web asset reference $relative" }
    $asset = Get-Item -Force -LiteralPath (Join-Path $Bundle "web/$relative") -ErrorAction SilentlyContinue
    if (!$asset -or $asset.PSIsContainer -or $asset.Length -eq 0) { throw "Missing or empty Web asset $relative" }
    if ($relative.EndsWith('.js', [StringComparison]::OrdinalIgnoreCase)) { $hasScript = $true }
}
if (!$hasScript) { throw 'Web index must reference its built JavaScript entry in /assets' }
$out = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$archive = Join-Path $out 'lx04-mate.tar.gz'
tar --format=ustar -czf $archive -C $Bundle @items
if ($LASTEXITCODE -ne 0) { throw 'Could not create LX04 release archive' }
Write-Output $archive
