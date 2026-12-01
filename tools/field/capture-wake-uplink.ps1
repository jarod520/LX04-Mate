param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [string]$GatewayPath,
    [string]$CorePath,
    [switch]$PauseInstalledMate,
    [switch]$PromptWake,
    [switch]$UseInstalledKeywords,
    [ValidateRange(5, 60)][int]$FirstPromptDelaySeconds = 5,
    [ValidateRange(30, 120)][int]$Seconds = 60
)
$ErrorActionPreference = 'Stop'
if ($PSBoundParameters.ContainsKey('FirstPromptDelaySeconds') -and !$PromptWake) {
    throw 'FirstPromptDelaySeconds requires PromptWake'
}
if ($PromptWake -and $FirstPromptDelaySeconds + 15 -ge $Seconds) {
    throw 'Allow at least five seconds after the final prompt, plus KWS startup time'
}
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw "ADB failed with exit code $LASTEXITCODE" }
}
function Get-InstalledState {
    Invoke-Device shell '/data/adb/lx04-mate/matectl status; pidof xiaonexus-resident xiaonexus-agent xiaonexus-supervisor xiaonexus-frida || :'
}
$baseline = Get-InstalledState
$wasRunning = [bool]($baseline -match '^running=\d+$')
if (!$wasRunning -and $baseline -notcontains 'stopped') { throw 'Cannot determine installed Mate state' }
if ($wasRunning -and !$PauseInstalledMate) { throw 'Use -PauseInstalledMate to capture while the installed Mate service is active' }
$output = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$bundle = "/data/adb/lx04-mate/releases/$Release"
$keywordRelease = $Release
if ($UseInstalledKeywords) {
    $active = $baseline | Where-Object { $_ -like 'release=*' } | Select-Object -First 1
    if ($active -cnotmatch '^release=([A-Za-z0-9][A-Za-z0-9._-]*)$') { throw 'Cannot determine installed keyword release' }
    $keywordRelease = $Matches[1]
}
$keywordPath = "/data/adb/lx04-mate/releases/$keywordRelease/kws/kw.txt"
$temp = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-wake-uplink.XXXXXX').Trim()
if ($temp -cnotmatch '^/data/local/tmp/lx04-wake-uplink\.[A-Za-z0-9]{6}$') { throw 'Unexpected temporary path' }
$port = $job = $null
$restoreMate = $false
try {
    $port = (Invoke-Device forward tcp:0 tcp:32089).Trim()
    if ($port -notmatch '^\d+$') { throw 'Cannot establish ADB forwarding' }
    $base = "http://127.0.0.1:$port/api/v0"
    $installGateway = "cp '$bundle/lx04-mate-gateway.bin' '$temp/gateway'"
    if ($GatewayPath) {
        Invoke-Device push (Resolve-Path -LiteralPath $GatewayPath).Path "$temp/gateway"
        $installGateway = "test -s '$temp/gateway'"
    }
    $core = "$bundle/hm-core"
    if ($CorePath) {
        $core = "$temp/hm-core.bin"
        Invoke-Device shell "test -s '$bundle/silero_vad.onnx'"
        Invoke-Device push (Resolve-Path -LiteralPath $CorePath).Path $core
        Invoke-Device shell "chmod 700 '$core'"
    }
    $setup = @"
set -eu
umask 077
$installGateway
mkdir '$temp/kws'
for name in hm-kws libonnxruntime.so libsherpa-onnx-c-api.so model run.sh; do
    ln -s '$bundle/kws'/"`$name" '$temp/kws'/"`$name"
done
cp '$keywordPath' '$temp/kws/kw.txt'
temp=$temp
core=$core
export HM_SILERO_VAD="$bundle/silero_vad.onnx"
seconds=$Seconds
capture_snapshots=0
wake_trace=1
export LX04_AEC_GAIN=32
"@
    $setup = ($setup + "`n" + (Get-Content -Raw -LiteralPath "$PSScriptRoot/capture-oem.sh")) -replace "`r", ''
    if ($wasRunning) {
        $restoreMate = $true
        Invoke-Device shell '/data/adb/lx04-mate/matectl stop'
        if ((Get-InstalledState) -notcontains 'stopped') { throw 'Installed Mate did not stop' }
    }
    $job = Start-Job -ArgumentList $AdbPath,$Device,$setup -ScriptBlock {
        param($adb,$device,$setup)
        & $adb -s $device shell $setup
        if ($LASTEXITCODE -ne 0) { throw 'Isolated gateway capture failed' }
    }
    $events = @{}
    $prompts = [System.Collections.Generic.List[object]]::new()
    $promptClock = [System.Diagnostics.Stopwatch]::new()
    $schedule = @()
    $running = $false
    $lastSpeaker = $null
    while ($job.State -in 'NotStarted','Running') {
        Receive-Job $job | Tee-Object -FilePath (Join-Path $output 'capture.log') -Append | Out-Host
        try {
            $speaker = (Invoke-RestMethod "$base/mode" -TimeoutSec 2).devices | Where-Object device -eq 'lx04-mate'
            $log = (Invoke-RestMethod "$base/voice/log" -TimeoutSec 2).events
        } catch {
            Start-Sleep -Milliseconds 500
            continue
        }
        if ($speaker) { $lastSpeaker = $speaker }
        if (!$running -and $speaker.kws.state -eq 'running' -and $speaker.mic.vad.endpoint.kind -eq 'silero') {
            $running = $true
            Write-Host "WAKE_TRACE_READY $([DateTimeOffset]::Now.ToString('o'))"
            if ($PromptWake) {
                $scheduleStart = [DateTimeOffset]::Now
                $promptClock.Start()
                $schedule = @(for ($index = 0; $index -lt 3; $index++) {
                    $scheduleStart.AddSeconds($FirstPromptDelaySeconds + 5 * $index)
                })
                $plan = ($schedule | ForEach-Object { $_.ToString('HH:mm:ss zzz') }) -join ', '
                "WAKE_PROMPT_SCHEDULE $plan" | Tee-Object -FilePath (Join-Path $output 'capture.log') -Append | Out-Host
            }
        }
        if ($PromptWake -and $promptClock.IsRunning -and $prompts.Count -lt 3 -and
            $promptClock.Elapsed.TotalSeconds -ge $FirstPromptDelaySeconds + 5 * $prompts.Count) {
            $stamp = (Invoke-Device shell 'date +%s.%N').Trim()
            if ($stamp -notmatch '^(\d+)\.(\d{9})$') { throw 'Unexpected device clock format' }
            $deviceMs = [long]$Matches[1] * 1000 + [long]$Matches[2].Substring(0, 3)
            $index = $prompts.Count + 1
            $prompts.Add([pscustomobject]@{ attempt = $index; device_ms = $deviceMs;
                scheduled_host_time = $schedule[$index - 1].ToString('o') })
            "SAY_WAKE attempt=$index device_ms=$deviceMs" | Tee-Object -FilePath (Join-Path $output 'capture.log') -Append | Out-Host
        }
        foreach ($entry in $log) {
            if ($entry.device -ne 'lx04-mate' -or $entry.kind -notin 'mic_speech_started','mic_segment_closed','keyword_source','keyword_wake','kws_suspect_wake_dropped') { continue }
            $events["$($entry.core_epoch):$($entry.seq)"] = $entry | Select-Object seq,ts_ms,ts,core_epoch,kind,reason,close_reason,duration_ms,keyword,fed_ms,lag_ms,kws_tier,wake_dur_ms,max_gap_ms,l2_passed,pre_wake_speech_ms,wake_level_delta_db,open_speech_elapsed_ms,provenance
        }
        Start-Sleep -Milliseconds 500
    }
    Receive-Job $job -Wait | Tee-Object -FilePath (Join-Path $output 'capture.log') -Append | Out-Host
    if (!$running -or $job.State -ne 'Completed' -or !$lastSpeaker.mic.vad.endpoint.stats.frames) {
        throw 'KWS and Silero were not ready during capture'
    }
    $expected = [math]::Ceiling($Seconds * 16000 / 1280) * 1280 * 2
    $post = Join-Path $output 'post.pcm'
    Invoke-Device pull "$temp/state/aec-measure/post.pcm" $post
    if ((Get-Item -LiteralPath $post).Length -ne $expected) { throw 'Incomplete post-AEC track' }
    $capturedEvents = @($events.Values | Sort-Object seq)
    $alignment = @()
    $hasTimeline = (Invoke-Device shell "if [ -s '$temp/state/aec-measure/uplink.csv' ]; then echo yes; fi") -eq 'yes'
    if (($GatewayPath -or $PromptWake) -and !$hasTimeline) { throw 'Missing uplink timeline' }
    if ($hasTimeline) {
        $timeline = Join-Path $output 'uplink.csv'
        Invoke-Device pull "$temp/state/aec-measure/uplink.csv" $timeline
        $rows = @(Import-Csv -LiteralPath $timeline -Header sample,seq,ts_ms,admission)
        if ($rows.Count -ne $expected / 2560) { throw 'Incomplete uplink timeline' }
        for ($i = 0; $i -lt $rows.Count; $i++) {
            if ($rows[$i].sample -ne ($i * 1280) -or $rows[$i].seq -notmatch '^\d+$' -or
                $rows[$i].ts_ms -notmatch '^\d+$' -or $rows[$i].admission -ne 'Admitted') {
                throw "Invalid or dropped uplink block at timeline row $i"
            }
        }
        $alignment = @(& "$PSScriptRoot/align-wake-uplink.ps1" -Timeline $rows -Events $capturedEvents)
        foreach ($prompt in $prompts) {
            if ($prompt.device_ms -lt [long]$rows[0].ts_ms -or $prompt.device_ms -gt [long]$rows[-1].ts_ms) {
                throw "Prompt $($prompt.attempt) falls outside the captured timeline"
            }
            $prior = $rows | Where-Object { [long]$_.ts_ms -le $prompt.device_ms } | Select-Object -Last 1
            $prompt | Add-Member -NotePropertyName preceding_uplink_sample -NotePropertyValue ([long]$prior.sample)
            $prompt | Add-Member -NotePropertyName preceding_uplink_delta_ms -NotePropertyValue ($prompt.device_ms - [long]$prior.ts_ms)
        }
    }
    $keywordHash = (Invoke-Device shell "sha256sum '$temp/kws/kw.txt'") -split '\s+' | Select-Object -First 1
    if ($keywordHash -cnotmatch '^[a-f0-9]{64}$') { throw 'Cannot verify captured keyword list' }
    [pscustomobject]@{ samples = $expected / 2; kws = $lastSpeaker.kws;
        keyword_release = $keywordRelease; keyword_sha256 = $keywordHash;
        vad = $lastSpeaker.mic.vad; events = $capturedEvents; alignment = $alignment; prompts = $prompts.ToArray() } |
        ConvertTo-Json -Depth 12 | Set-Content -LiteralPath (Join-Path $output 'wake-events.json') -Encoding utf8
    if ($PromptWake -and $prompts.Count -ne 3) { throw 'Capture ended before all three prompts' }
} finally {
    try {
        if ($job) { Remove-Job $job -Force }
        Invoke-Device shell "test ! -L '$temp' && test `$(readlink -f '$temp') = '$temp' && rm -r -- '$temp'"
    } finally {
        try {
            if ($port -match '^\d+$') { Invoke-Device forward --remove "tcp:$port" }
        } finally {
            if ($restoreMate) { Invoke-Device shell '/data/adb/lx04-mate/matectl start' }
        }
    }
    $final = Get-InstalledState
    if (Compare-Object ($baseline -replace '^running=\d+$','running') ($final -replace '^running=\d+$','running') -SyncWindow 0) {
        throw 'Installed Mate status or XiaoNexus PIDs changed'
    }
}
