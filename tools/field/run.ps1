param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [ValidateRange(10, 300)][int]$Seconds = 90,
    [switch]$Preflight, [switch]$StopAfterAnswer, [switch]$WakeOnly, [switch]$RequireWeb
)
$ErrorActionPreference = 'Stop'
if ($WakeOnly -and $StopAfterAnswer) { throw 'WakeOnly cannot be combined with StopAfterAnswer' }
$ctl = '/data/adb/lx04-mate/matectl'
function Invoke-Lx04Adb {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw 'LX04 ADB command failed' }
}
function Get-MediaVolume {
    $music = Invoke-Lx04Adb shell dumpsys audio | Select-String '^\s*- STREAM_MUSIC:' -Context 0, 6 | Select-Object -First 1
    $current = $music.Context.PostContext | Where-Object { $_ -match '^\s*Current:' } | Select-Object -First 1
    if ($current -match '2 \(speaker\): (\d+)') { return [int]$Matches[1] }
    throw 'Could not read LX04 speaker media volume'
}
function Get-XiaoNexusPids {
    $output = & $AdbPath -s $Device shell 'pidof xiaonexus-resident xiaonexus-agent xiaonexus-supervisor xiaonexus-frida'
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne 1) { throw 'Could not read XiaoNexus process state' }
    (($output -join ' ') -split '\s+' | Where-Object { $_ } | Sort-Object) -join ' '
}

$initial = Invoke-Lx04Adb shell "$ctl status"
$oldRelease = $initial | Where-Object { $_ -like 'release=*' } | Select-Object -First 1
if ($oldRelease -notmatch '^release=([A-Za-z0-9][A-Za-z0-9._-]*)$' -or $initial -notcontains 'stopped') {
    throw 'Select an existing release and stop Home Mate before field testing'
}
$oldRelease = $Matches[1]
$volume = Get-MediaVolume
$pids = Get-XiaoNexusPids
$port = (Invoke-Lx04Adb forward tcp:0 tcp:31889).Trim()
if ($port -notmatch '^\d+$') { throw 'Cannot establish ADB forwarding' }
$origin = "http://127.0.0.1:$port"
$base = "$origin/api/v0"
$selected = $false
try {
    Invoke-Lx04Adb shell "$ctl activate $Release"
    $selected = $true
    Invoke-Lx04Adb shell "$ctl start"
    $ready = $false
    for ($attempt = 0; $attempt -lt 45; $attempt++) {
        try {
            $mode = Invoke-RestMethod "$base/mode" -TimeoutSec 2
            $speaker = $mode.devices | Where-Object device -eq 'lx04-mate'
            if ($speaker.kws.state -eq 'running' -and $speaker.mic.vad.endpoint.kind -eq 'silero' -and $speaker.mic.vad.endpoint.stats.frames -gt 0) {
                $ready = $true
                break
            }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (!$ready) { throw 'KWS or shared capture with Silero did not become ready' }
    if ($RequireWeb) {
        $page = Invoke-WebRequest "$origin/" -UseBasicParsing -TimeoutSec 5
        if ($page.Content -notmatch 'src="(/assets/index-[A-Za-z0-9_-]+\.js)"') {
            throw 'Core did not serve the Web console entry page'
        }
        $entryPath = $Matches[1]
        $entry = Invoke-WebRequest "$origin$entryPath" -UseBasicParsing -TimeoutSec 5
        if ($entry.RawContentLength -le 0 -or $entry.Headers['Content-Type'] -notmatch '(?:javascript|ecmascript)') {
            throw 'Core did not serve the Web console JavaScript entry'
        }
        [pscustomobject]@{ web_index = $page.StatusCode; web_entry = $entry.StatusCode } | ConvertTo-Json -Compress
    }
    $services = Invoke-RestMethod "$base/config/services" -TimeoutSec 3
    $missing = @(@('asr', 'llm', 'tts') | Where-Object { !$services.$_.configured -or !$services.$_.api_key_set })
    [pscustomobject]@{
        release = $Release
        kws = $speaker.kws.state
        endpoint = $speaker.mic.vad.endpoint.kind
        frames = $speaker.mic.vad.endpoint.stats.frames
        speaker_volume = $volume
        missing_cloud_configuration = $missing
    } | ConvertTo-Json -Compress
    if ($Preflight) { return }
    if (!$WakeOnly -and $missing.Count) { throw "Missing cloud configuration: $($missing -join ', ')" }
    if ($WakeOnly) {
        $wakeEvents = @('keyword_source','keyword_wake','kws_bare_wake_confirmed','asr_wake_admitted','mic_ignored_unwoken')
        $seenEvents = [Collections.Generic.HashSet[string]]::new()
        $before = (Invoke-RestMethod "$base/voice/log" -TimeoutSec 3).events
        foreach ($event in $before) { $null = $seenEvents.Add("$($event.core_epoch)/$($event.seq)") }
        Write-Output "READY $Seconds seconds. Say only the wake word when prompted."
    } else {
        Write-Output "READY $Seconds seconds. Say 你好高达, pause briefly, then ask a complete question."
    }
    $elapsed = [Diagnostics.Stopwatch]::StartNew()
    $previous = $null
    $answer = $null
    $events = @()
    while ($elapsed.Elapsed.TotalSeconds -lt $Seconds) {
        $mode = Invoke-RestMethod "$base/mode" -TimeoutSec 3
        $speaker = $mode.devices | Where-Object device -eq 'lx04-mate'
        $counters = $speaker.mic.counters
        $sample = [pscustomobject]@{
            activity = $speaker.activity
            kws_reported_hits = $speaker.kws.detections
            speech_started = $counters.speech_started
            quiet_closes = $counters.close_quiet
            asr_inflight = $counters.asr_inflight
            asr_failed = $counters.asr_failed
        } | ConvertTo-Json -Compress
        if ($sample -ne $previous) { Write-Output $sample; $previous = $sample }
        $events = @((Invoke-RestMethod "$base/voice/log" -TimeoutSec 3).events |
            Where-Object device -eq 'lx04-mate' | Sort-Object seq)
        if ($WakeOnly) {
            foreach ($event in $events) {
                if ($event.kind -in $wakeEvents -and $seenEvents.Add("$($event.core_epoch)/$($event.seq)")) {
                    $event | Select-Object seq,ts_ms,kind,provenance,rms_dbfs,kws_tier,wake_dur_ms,max_gap_ms,l2_passed,self_heard |
                        ConvertTo-Json -Depth 4 -Compress
                }
            }
            Start-Sleep -Seconds 1
            continue
        }
        foreach ($streamed in ($events | Where-Object { $_.kind -eq 'tts_streamed' -and $_.chunks -gt 0 -and $_.play })) {
            $receipt = $events | Where-Object {
                $_.kind -eq 'play_finished' -and $_.play_id -ceq $streamed.play -and ($_.played_ms -gt 0 -or $_.consumed_ms -gt 0)
            } | Select-Object -First 1
            if ($receipt) {
                $answer = [pscustomobject]@{
                    play_id = $streamed.play
                    chunks = $streamed.chunks
                    played_ms = $receipt.played_ms
                    consumed_ms = $receipt.consumed_ms
                }
                break
            }
        }
        if ($StopAfterAnswer -and $answer) { break }
        Start-Sleep -Seconds 1
    }
    if ($WakeOnly) { return }
    $events | Where-Object { $_.kind -in 'keyword_source','keyword_wake','asr_wake_admitted','mic_ignored_unwoken','participation_decision','mic_segment_closed','mic_transcript_source','request_started','tts_streamed','play_finished' } |
        Select-Object seq,ts_ms,kind,outcome,reason,provenance,rms_dbfs,kws_tier,wake_dur_ms,max_gap_ms,l2_passed,duration_ms,close_reason,play,play_id,chunks,played_ms,consumed_ms | ConvertTo-Json -Compress
    [pscustomobject]@{ streamed_answer = $answer } | ConvertTo-Json -Compress
    if ($StopAfterAnswer -and !$answer) { throw 'No streamed answer with a matching device completion within the field window' }
} finally {
    try {
        if ($selected) { Invoke-Lx04Adb shell "$ctl stop && $ctl activate $oldRelease && $ctl status" }
    } finally { Invoke-Lx04Adb forward --remove "tcp:$port" }
    $finalVolume = Get-MediaVolume
    $finalPids = Get-XiaoNexusPids
    [pscustomobject]@{ speaker_volume_before = $volume; speaker_volume_after = $finalVolume; xiaonexus_pid_match = ($finalPids -eq $pids) } | ConvertTo-Json -Compress
}
