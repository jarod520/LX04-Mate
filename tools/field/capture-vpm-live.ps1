param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [string]$InputPcm
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw "ADB failed with exit code $LASTEXITCODE" }
}
$build = "$PSScriptRoot/../../build/audio-probe"
$capture = (Resolve-Path -LiteralPath "$build/audio-probe").Path
$vpm = (Resolve-Path -LiteralPath "$build/vpm-replay-probe").Path
$runner = "/data/adb/lx04-mate/releases/$Release/kws/run.sh"
Invoke-Device shell "test -x '$runner'"
$hash = ((Invoke-Device shell 'sha256sum /system/lib/libvpm.so') -split '\s+')[0]
if ($hash -cne 'ad2fe912865e8af2442e9db41490674d454073df281a9de21b961d1666b8829c') {
    throw 'VPM ABI has not been verified for this library hash'
}
$mode = 'live'
if ($InputPcm) {
    $pcm = Get-Item -LiteralPath $InputPcm
    if ($pcm.PSIsContainer -or $pcm.Length -ne 1920000) {
        throw 'Expected 20 seconds of 16 kHz, three-channel S16LE PCM'
    }
    $mode = 'replay'
}
$output = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$remote = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-vpm-field.XXXXXX').Trim()
if ($remote -cnotmatch '^/data/local/tmp/lx04-vpm-field\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    Invoke-Device push $capture "$remote/capture"
    Invoke-Device push $vpm "$remote/vpm"
    if ($mode -eq 'replay') { Invoke-Device push $pcm.FullName "$remote/record.pcm" }
    $script = (Get-Content -LiteralPath "$PSScriptRoot/capture-vpm-live.sh" -Raw) -replace "`r", ''
    $script | & $AdbPath -s $Device shell "sh -s '$remote' '$runner' '$mode'" |
        Tee-Object -FilePath (Join-Path $output 'capture.log')
    $status = $LASTEXITCODE
    foreach ($file in 'vpm.log','kws.jsonl','kws.log','before.log','after.log') {
        if ($status -eq 0) { Invoke-Device pull "$remote/$file" $output }
        else { & $AdbPath -s $Device pull "$remote/$file" $output 2>$null }
    }
    if ($status -ne 0) { throw "Live VPM capture failed with exit code $status" }
    if (($mode -eq 'live' -and !(Select-String -Quiet -Path (Join-Path $output 'capture.log') -Pattern 'frames=320000 target=320000 .* xruns=0 ')) -or
        !(Select-String -Quiet -Path (Join-Path $output 'vpm.log') -Pattern '^input_blocks=1000 callbacks=[1-9][0-9]* bytes=640000$')) {
        throw 'Capture or enhanced PCM sample count differs from the 20-second target'
    }
    $events = @(Get-Content -LiteralPath (Join-Path $output 'kws.jsonl') | ConvertFrom-Json)
    $hits = @($events | Where-Object event -eq 'keyword')
    $end = @($events | Where-Object event -eq 'exit')
    if ($end.Count -ne 1 -or $end[0].fed_samples -ne 320000 -or $end[0].detections -ne $hits.Count) {
        throw 'KWS exit does not account for all samples and detections'
    }
    [pscustomobject]@{ samples = $end[0].fed_samples; detections = $hits.Count }
    $hits | Select-Object keyword, fed_ms, tier, l2_passed
} finally {
    Invoke-Device shell "rm -f '$remote/capture' '$remote/vpm' '$remote/record.pcm' '$remote/processed.pcm' '$remote/kws.jsonl' '$remote/kws.log' '$remote/vpm.log' '$remote/before.log' '$remote/after.log' && rmdir '$remote'"
}
