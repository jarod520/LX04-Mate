param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw "ADB failed with exit code $LASTEXITCODE" }
}
$probe = (Resolve-Path -LiteralPath "$PSScriptRoot/../../build/audio-probe/audio-probe").Path
$split = "$PSScriptRoot/split-lx04-mics.mjs"
$null = Get-Command node -ErrorAction Stop
$output = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$raw = Join-Path $output 'capture.pcm'
$remote = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-mic-field.XXXXXX').Trim()
if ($remote -cnotmatch '^/data/local/tmp/lx04-mic-field\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    Invoke-Device push $probe "$remote/audio-probe"
    Invoke-Device shell "chmod 700 '$remote/audio-probe' && umask 077 && '$remote/audio-probe' input-record '$remote/capture.pcm'" |
        ForEach-Object { Write-Host $_ }
    Invoke-Device pull "$remote/capture.pcm" $raw
    if ((Get-Item -LiteralPath $raw).Length -ne (20 * 16000 * 6)) { throw 'Incomplete LX04 recording' }
    & node $split $raw (Join-Path $output 'tracks')
    if ($LASTEXITCODE -ne 0) { throw 'Splitting LX04 microphone tracks failed' }
} finally {
    Invoke-Device shell "rm -f '$remote/audio-probe' '$remote/capture.pcm' && rmdir '$remote'"
}
