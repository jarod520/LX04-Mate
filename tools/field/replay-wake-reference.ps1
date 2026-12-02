param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$RuntimeRelease,
    [Parameter(Mandatory)][string]$KwsPath,
    [Parameter(Mandatory)][string]$ModelDirectory,
    [Parameter(Mandatory)][string]$KeywordsPath,
    [Parameter(Mandatory)][string]$PrimaryPcm,
    [Parameter(Mandatory)][string]$ReferencePcm,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [string]$PromptsPath,
    [switch]$Paced
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw "ADB $($args[0]) failed with exit code $LASTEXITCODE" }
}
$primary = Get-Item -LiteralPath $PrimaryPcm
$reference = Get-Item -LiteralPath $ReferencePcm
if ($primary.PSIsContainer -or $reference.PSIsContainer -or !$primary.Length -or
    $primary.Length % 2 -or $primary.Length -ne $reference.Length) {
    throw 'Expected two nonempty, equal-length 16 kHz mono S16LE tracks'
}
$frames = $primary.Length / 2
if ($PromptsPath -and $frames -ne 1920000) { throw 'A marked replay needs 120 seconds of aligned tracks' }
$files = [ordered]@{
    'hm-kws' = $KwsPath
    'tokens.txt' = Join-Path $ModelDirectory 'tokens.txt'
    'encoder.onnx' = Join-Path $ModelDirectory 'encoder.onnx'
    'decoder.onnx' = Join-Path $ModelDirectory 'decoder.onnx'
    'joiner.onnx' = Join-Path $ModelDirectory 'joiner.onnx'
    'kw.txt' = $KeywordsPath
    'primary.pcm' = $primary.FullName
    'reference.pcm' = $reference.FullName
}
foreach ($name in @($files.Keys)) {
    $file = Get-Item -LiteralPath $files[$name]
    if ($file.PSIsContainer -or !$file.Length) { throw "Expected a nonempty file for $name" }
    $files[$name] = $file.FullName
}
$runtime = "/data/adb/lx04-mate/releases/$RuntimeRelease/kws"
Invoke-Device shell "test -r '$runtime/libsherpa-onnx-c-api.so' && test -r '$runtime/libonnxruntime.so'"
if (Test-Path -LiteralPath $OutputDirectory) { throw 'Choose a new output directory' }
$output = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$remote = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-reference-replay.XXXXXX').Trim()
if ($remote -cnotmatch '^/data/local/tmp/lx04-reference-replay\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    foreach ($name in $files.Keys) {
        Invoke-Device push $files[$name] "$remote/$name" | Out-Host
    }
    $eventsPath = Join-Path $output 'kws.jsonl'
    $paceArg = if ($Paced) { ' --pace' } else { '' }
    $flags = '--threshold 0.07 --score 4.0 --l2-threshold 0.045 --l2-score 2.20 --min-wake-ms 400 --max-wake-ms 1400 --max-token-gap-ms 420 --l2-min-tokens 7 --trailing-blanks 0'
    $command = @"
set -eu
cd '$remote'
chmod 700 hm-kws
export LD_LIBRARY_PATH='$runtime' LX04_KWS_REPLAY_REFERENCE=reference.pcm
./hm-kws --tokens tokens.txt --encoder encoder.onnx --decoder decoder.onnx --joiner joiner.onnx --keywords-file kw.txt $flags$paceArg < primary.pcm 2> kws.log || { cat kws.log >&2; exit 1; }
"@
    Invoke-Device shell ($command -replace "`r", '') | Set-Content -LiteralPath $eventsPath -Encoding utf8
    Invoke-Device pull "$remote/kws.log" (Join-Path $output 'kws.log') | Out-Host
    $events = @(Get-Content -LiteralPath $eventsPath | ConvertFrom-Json)
    $ready = @($events | Where-Object event -eq 'ready')
    $end = @($events | Where-Object event -eq 'exit')
    $candidates = @($events | Where-Object event -eq 'keyword')
    if ($ready.Count -ne 1 -or $end.Count -ne 1 -or $end[0].fed_samples -ne $frames -or $end[0].detections -ne $candidates.Count) {
        throw 'KWS event log does not account for the complete input audio'
    }
    if ($PromptsPath) {
        & "$PSScriptRoot/score-marked-wake.ps1" -PromptsPath $PromptsPath -EventsPath $eventsPath |
            Tee-Object -FilePath (Join-Path $output 'score.json')
    } else {
        [pscustomobject]@{ frames=$frames; candidates=$candidates.Count; uptime_ms=$end[0].uptime_ms; paced=[bool]$Paced } |
            ConvertTo-Json
    }
} finally {
    $remoteFiles = (@($files.Keys) + 'kws.log' | ForEach-Object { "'$remote/$_'" }) -join ' '
    Invoke-Device shell "rm -f $remoteFiles && rmdir '$remote'"
}
