param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][string]$GatewayPath,
    [Parameter(Mandatory)][string]$FixturePath,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$CoreRelease,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [ValidateSet(1, 8, 16, 32, 64)][int]$Gain = 1,
    [switch]$DoubleTalk,
    [switch]$ExperimentalBargeIn
)
$ErrorActionPreference = 'Stop'
if ($ExperimentalBargeIn -and !$DoubleTalk) { throw 'ExperimentalBargeIn requires DoubleTalk' }
function Invoke-Lx04Adb {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw 'LX04 ADB command failed' }
}

if ((Invoke-Lx04Adb shell '/data/adb/lx04-mate/matectl status') -notcontains 'stopped') {
    throw 'Stop the deployed Home Mate instance before measuring AEC'
}
$gateway = (Resolve-Path -LiteralPath $GatewayPath).Path
$fixture = (Resolve-Path -LiteralPath $FixturePath).Path
if (Test-Path -LiteralPath $OutputDirectory) { throw 'Choose a new output directory' }
$output = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$seconds = if ($DoubleTalk) { 100 } else { 55 }
$temp = (Invoke-Lx04Adb shell 'mktemp -d /data/local/tmp/lx04-aec-field.XXXXXX').Trim()
if ($temp -cnotmatch '^/data/local/tmp/lx04-aec-field\.[A-Za-z0-9]+$') {
    throw 'Unexpected device temporary directory'
}
$port = $job = $null
$timeline = Join-Path $output 'timeline.log'
function Write-Marker([string]$Label) {
    $timestamp = (Invoke-Lx04Adb shell 'date +%s.%N').Trim()
    "$Label $timestamp" | Tee-Object -FilePath $timeline -Append
}
function Get-BargeState {
    $deviceState = (Invoke-RestMethod "$api/mode" -TimeoutSec 3).devices | Where-Object device -eq 'lx04-mate'
    if ($null -eq $deviceState.barge.stops -or $null -eq $deviceState.barge.suppressed -or $null -eq $deviceState.barge.ignored) {
        throw 'Core did not expose the LX04 barge-in counters'
    }
    $deviceState
}
function Invoke-Fixture([string]$Label) {
    if ($ExperimentalBargeIn) { $before = Get-BargeState }
    Write-Marker $Label
    $reply = Invoke-RestMethod "$api/diagnostics/tests/play_asset" -Method Post -ContentType 'application/json' `
        -Body '{"asset":"fixture.wav","device":"lx04-mate"}' -TimeoutSec 25
    $reply | Select-Object ok,stage,duration_ms | ConvertTo-Json -Compress |
        Tee-Object -FilePath $timeline -Append
    Write-Marker "${Label}_END"
    if ($ExperimentalBargeIn) {
        $after = Get-BargeState
        [pscustomobject]@{
            phase = $Label
            duplex = $after.duplex
            stops = $after.barge.stops - $before.barge.stops
            suppressed = $after.barge.suppressed - $before.barge.suppressed
            ignored = $after.barge.ignored - $before.barge.ignored
        } | ConvertTo-Json -Depth 4 -Compress | Tee-Object -FilePath $timeline -Append
    }
    if (!$reply.ok -or $reply.stage -ne 'device_confirmed') { throw 'Playback was not confirmed by LX04' }
}

try {
    Invoke-Lx04Adb shell "mkdir -p '$temp/data/assets'; dumpsys audio | grep -A5 'STREAM_MUSIC:' | head -6" |
        Tee-Object -FilePath $timeline
    Invoke-Lx04Adb push $gateway "$temp/gateway"
    Invoke-Lx04Adb push $fixture "$temp/data/assets/fixture.wav"
    $port = (Invoke-Lx04Adb forward tcp:0 tcp:32089).Trim()
    if ($port -cnotmatch '^[0-9]+$') { throw 'Unexpected ADB forward port' }
    $api = "http://127.0.0.1:$port/api/v0"
    $runner = (Get-Content -Raw -LiteralPath "$PSScriptRoot/capture-oem.sh").Replace("`r`n", "`n")
    $remote = "temp=$temp`ncore=/data/adb/lx04-mate/releases/$CoreRelease/hm-core`nseconds=$seconds`nLX04_AEC_GAIN=$Gain`nexport LX04_AEC_GAIN`nplayback_gain=1`nexperimental_barge_in=$([int][bool]$ExperimentalBargeIn)`ncapture_snapshots=0`n" + $runner
    $job = Start-Job -ArgumentList $AdbPath,$Device,$remote -ScriptBlock {
        param($adb, $device, $script)
        & $adb -s $device shell $script
        if ($LASTEXITCODE -ne 0) { throw 'LX04 AEC capture failed' }
    }
    $online = $false
    $deadline = (Get-Date).AddSeconds(12)
    do {
        try {
            $mode = Invoke-RestMethod "$api/mode" -TimeoutSec 1
            $online = [bool](($mode.devices | Where-Object device -eq 'lx04-mate').mic.session)
        } catch { $online = $false }
        if (!$online) { Start-Sleep -Milliseconds 250 }
    } until ($online -or (Get-Date) -ge $deadline -or $job.State -in 'Completed','Failed','Stopped')
    if (!$online) { throw 'Isolated LX04 gateway did not start a microphone session' }

    Write-Marker 'QUIET'
    if ($DoubleTalk) {
        Start-Sleep -Seconds 12
        Write-Marker 'NEAR_ONLY_READ_NOW'
        Start-Sleep -Seconds 18
    } else {
        Start-Sleep -Seconds 3
    }
    Invoke-Fixture 'PLAYBACK_ONLY'
    if ($DoubleTalk) {
        Write-Marker 'READ_WHEN_NEXT_PLAYBACK_STARTS'
        Start-Sleep -Seconds 7
        Invoke-Fixture 'DOUBLE_TALK'
    } else {
        Start-Sleep -Seconds 3
        Invoke-Fixture 'PLAYBACK_REPEAT'
    }

    $log = Join-Path $output 'capture.log'
    $captureJob = $job
    $job = $null
    Receive-Job -Job $captureJob -Wait -AutoRemoveJob | Tee-Object -FilePath $log
    if (!(Select-String -LiteralPath $log -SimpleMatch "gain=$Gain, shared capture reference" -Quiet)) {
        throw "Gateway did not report AEC gain $Gain"
    }
    $expected = [Math]::Ceiling($seconds * 16000 / 1280) * 1280 * 2
    foreach ($track in 'pre','post','ref') {
        $file = Join-Path $output "$track.pcm"
        Invoke-Lx04Adb pull "$temp/state/aec-measure/$track.pcm" $file
        if ((Get-Item -LiteralPath $file).Length -ne $expected) { throw "Incomplete $track track" }
    }
    Invoke-Lx04Adb shell "dumpsys audio | grep -A5 'STREAM_MUSIC:' | head -6" |
        Tee-Object -FilePath $timeline -Append
} finally {
    try {
        if ($job) { Receive-Job -Job $job -Wait -AutoRemoveJob -ErrorAction Continue }
    } finally {
        try {
            if ($port -match '^[0-9]+$') { Invoke-Lx04Adb forward --remove "tcp:$port" }
        } finally {
            Invoke-Lx04Adb shell "rm -rf -- '$temp'; test ! -e '$temp'"
        }
    }
}
