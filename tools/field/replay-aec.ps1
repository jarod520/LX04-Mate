param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][string]$CapturePath,
    [Parameter(Mandatory)][ValidateSet(1,8,16,32,64)][int]$Gain,
    [Parameter(Mandatory)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw "ADB failed with exit code $LASTEXITCODE" }
}
$binary = (Resolve-Path -LiteralPath "$PSScriptRoot/../../build/audio-probe/aec-replay").Path
$capture = Get-Item -LiteralPath $CapturePath
if (!$capture.Length -or $capture.Length % (320 * 6)) { throw 'Expected complete three-channel 20 ms frames' }
$null = Get-Command node -ErrorAction Stop
$output = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$processed = Join-Path $output 'capture.pcm'
$remote = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-aec-replay.XXXXXX').Trim()
if ($remote -cnotmatch '^/data/local/tmp/lx04-aec-replay\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    Invoke-Device push $binary "$remote/aec-replay"
    Invoke-Device push $capture.FullName "$remote/in.pcm"
    Invoke-Device shell "umask 077 && chmod 700 '$remote/aec-replay' && '$remote/aec-replay' '$remote/in.pcm' '$remote/out.pcm' $Gain"
    Invoke-Device pull "$remote/out.pcm" $processed
    if ((Get-Item -LiteralPath $processed).Length -ne $capture.Length) { throw 'Incomplete AEC output' }
    & node "$PSScriptRoot/split-lx04-mics.mjs" $processed (Join-Path $output 'tracks')
    if ($LASTEXITCODE -ne 0) { throw 'Splitting processed microphone tracks failed' }
} finally {
    Invoke-Device shell "rm -f '$remote/aec-replay' '$remote/in.pcm' '$remote/out.pcm' && rmdir '$remote'"
}
