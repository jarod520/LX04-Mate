param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [ValidateRange(10, 300)][int]$Seconds = 90,
    [switch]$Preflight, [switch]$StopAfterAnswer, [switch]$WakeOnly, [switch]$RequireWeb, [switch]$RequireFollowUp, [switch]$PrepareWakeAck, [switch]$RequireOneShot,
    [switch]$PauseInstalledMate, [switch]$RequireVpm,
    [string]$DialogReport,
    [ValidateRange(1,20)][int]$WakeTrials,
    [string]$WakeReport
)
$ErrorActionPreference = 'Stop'
if (($WakeOnly -and ($StopAfterAnswer -or $RequireFollowUp)) -or ($StopAfterAnswer -and $RequireFollowUp)) {
    throw 'Choose at most one of WakeOnly, StopAfterAnswer and RequireFollowUp'
}
if ($RequireOneShot -and ($Preflight -or $WakeOnly -or $StopAfterAnswer -or $RequireFollowUp)) {
    throw 'RequireOneShot must run in its own field window'
}
if ($Preflight -and ($WakeOnly -or $StopAfterAnswer -or $RequireFollowUp -or $DialogReport)) {
    throw 'Preflight cannot be combined with a timed field test'
}
if ([bool]$WakeTrials -ne [bool]$WakeReport) { throw 'Pass both WakeTrials and WakeReport' }
if ($WakeTrials -and ($Preflight -or $StopAfterAnswer -or $RequireFollowUp -or $RequireOneShot -or $DialogReport)) {
    throw 'WakeTrials must run in its own field window'
}
if ($DialogReport -and (Test-Path -LiteralPath $DialogReport)) { throw 'Dialog report path already exists' }
if ($WakeReport -and (Test-Path -LiteralPath $WakeReport)) { throw 'Wake report path already exists' }
$ctl = '/data/adb/lx04-mate/matectl'
function Invoke-Lx04Adb {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw 'LX04 ADB command failed' }
}
function Save-FieldReport([string]$path, [string]$report) {
    $fullPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($path)
    $file = [IO.File]::Open($fullPath, [IO.FileMode]::CreateNew)
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes($report + [Environment]::NewLine)
        $file.Write($bytes, 0, $bytes.Length)
    } finally { $file.Dispose() }
}
function Get-MediaVolumeSnapshot {
    $rows = @(Invoke-Lx04Adb shell dumpsys audio)
    $music = $rows | Select-String '^\s*- STREAM_MUSIC:' -Context 0, 6 | Select-Object -First 1
    $current = $music.Context.PostContext | Where-Object { $_ -match '^\s*Current:' } | Select-Object -First 1
    if ($current -notmatch '2 \(speaker\): (\d+)') { throw 'Could not read LX04 speaker media volume' }
    $speaker = [int]$Matches[1]
    [pscustomobject]@{
        speaker = $speaker
        event_log_available = [bool]($rows -match '^\s*Audio event log: volume changes')
        media_commands = @($rows -match '^\s*\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}:\d+\s+(?:(?:set|adjust)StreamVolume\(stream:STREAM_MUSIC\b|adjustSuggestedStreamVolume\(sugg:STREAM_MUSIC\s+dir:(?!ADJUST_SAME\b))')
        default_stream_adjustments = @($rows -match '^\s*\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}:\d+\s+adjustSuggestedStreamVolume\(sugg:USE_DEFAULT_STREAM_TYPE\s+dir:(?!ADJUST_SAME\b)')
    }
}
function Get-GatewayAudioSnapshot {
    $path = '/data/adb/lx04-mate/gateway-state/state.json'
    $raw = Invoke-Lx04Adb shell "if [ -e '$path' ]; then cat '$path'; fi"
    if (!$raw) { return $null }
    $snapshot = ($raw -join "`n") | ConvertFrom-Json
    if (($snapshot.volume -isnot [long] -and $snapshot.volume -isnot [int]) -or
        $snapshot.volume -lt 0 -or $snapshot.volume -gt 127 -or $snapshot.muted -isnot [bool]) {
        throw 'Invalid persisted Mate gateway audio state'
    }
    $snapshot | Select-Object volume, muted
}
function Get-VpmLog {
    Invoke-Lx04Adb shell 'grep -F "[vpm]" /data/adb/lx04-mate/gateway.log || :'
}
$vpmCheckpointPattern = '\[vpm\] submitted=\d+ received=[1-9]\d* queued_frames=\d+'
function Get-XiaoNexusPids {
    $output = & $AdbPath -s $Device shell 'pidof xiaonexus-resident xiaonexus-agent xiaonexus-supervisor xiaonexus-frida'
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne 1) { throw 'Could not read XiaoNexus process state' }
    (($output -join ' ') -split '\s+' | Where-Object { $_ } | Sort-Object) -join ' '
}

$initial = Invoke-Lx04Adb shell "$ctl status"
$oldRelease = $initial | Where-Object { $_ -like 'release=*' } | Select-Object -First 1
if ($oldRelease -notmatch '^release=([A-Za-z0-9][A-Za-z0-9._-]*)$') {
    throw 'Select an existing release before field testing'
}
$oldRelease = $Matches[1]
$wasRunning = [bool]($initial -match '^running=\d+$')
if ($initial -contains 'mode=xiaoai-pinned' -or (!$wasRunning -and $initial -notcontains 'stopped')) {
    throw 'Field testing requires a stopped or running Mate that is not pinned to XiaoAI'
}
if ($wasRunning -and !$PauseInstalledMate) { throw 'Stop Mate first or pass -PauseInstalledMate' }
$initialAudio = Get-MediaVolumeSnapshot
$initialGatewayAudio = Get-GatewayAudioSnapshot
if (!$initialAudio.event_log_available) { throw 'Android volume event log is unavailable before the field window' }
$pids = Get-XiaoNexusPids
$stockPid = Invoke-Lx04Adb shell 'pidof MiVpmService'
$port = (Invoke-Lx04Adb forward tcp:0 tcp:31889).Trim()
if ($port -notmatch '^\d+$') { throw 'Cannot establish ADB forwarding' }
$origin = "http://127.0.0.1:$port"
$base = "$origin/api/v0"
$activationAttempted = $false
$selected = $false
$restoreRunning = $false
$gatewayVolumeCommands = 0
$dialogBaseline = $null
$dialogReportError = $null
try {
    if ($wasRunning) {
        $restoreRunning = $true
        Invoke-Lx04Adb shell "$ctl stop"
        if ((Invoke-Lx04Adb shell "$ctl status") -notcontains 'stopped') { throw 'Installed Mate did not stop' }
    }
    # ADB can lose the result after activate has changed the selected release.
    $activationAttempted = $true
    Invoke-Lx04Adb shell "$ctl activate $Release"
    $selected = $true
    $kwsLayout = (Invoke-Lx04Adb shell "if [ -f /data/adb/lx04-mate/releases/$Release/kws/parallel-first-pass ]; then echo parallel; elif [ -f /data/adb/lx04-mate/releases/$Release/gateway-dual-kws ] || [ -f /data/adb/lx04-mate/releases/$Release/soft-reference.f32 ]; then echo dual; fi")
    $dualKws = $kwsLayout -eq 'dual'
    Invoke-Lx04Adb shell "$ctl start"
    $ready = $false
    $readyAttempts = if ($kwsLayout -in 'dual','parallel') { 65 } else { 45 }
    for ($attempt = 0; $attempt -lt $readyAttempts; $attempt++) {
        try {
            $mode = Invoke-RestMethod "$base/mode" -TimeoutSec 2
            $speaker = $mode.devices | Where-Object device -eq 'lx04-mate'
            if ($speaker.kws.state -eq 'running' -and $speaker.mic.vad.endpoint.kind -eq 'silero' -and $speaker.mic.vad.endpoint.stats.frames -gt 0) {
                $bothKwsReady = !$dualKws -or (Invoke-Lx04Adb shell 'grep -F "[kws-dual] both sidecars ready" /data/adb/lx04-mate/gateway.log || :')
                if ($bothKwsReady -and (!$RequireVpm -or (Get-VpmLog) -match $vpmCheckpointPattern)) {
                    $ready = $true
                    break
                }
            }
        } catch { }
        Start-Sleep -Seconds 1
    }
    if (!$ready) { throw 'KWS, Silero capture or requested VPM audio did not become ready' }
    if ($RequireWeb) {
        $page = Invoke-WebRequest "$origin/" -UseBasicParsing -TimeoutSec 5
        $assetReferences = [regex]::Matches($page.Content, '(?i)\b(?:src|href)\s*=\s*["''](?<path>/assets/[A-Za-z0-9._/-]+)["'']')
        $assetPaths = @($assetReferences | ForEach-Object { $_.Groups['path'].Value } | Select-Object -Unique)
        if (!($assetPaths -match '\.js$')) {
            throw 'Core did not serve the Web console entry page'
        }
        $web = [ordered]@{ web_index = $page.StatusCode; web_entry = $null; web_stylesheet = $null }
        foreach ($assetPath in $assetPaths) {
            if ($assetPath.TrimStart('/').Split('/') -match '^(?:\.|\.\.|)$') { throw "Invalid Web asset reference $assetPath" }
            $asset = Invoke-WebRequest "$origin$assetPath" -UseBasicParsing -TimeoutSec 5
            if ($asset.RawContentLength -le 0) { throw "Core served an empty Web asset: $assetPath" }
            if ($assetPath -match '\.js$') {
                if ($asset.Headers['Content-Type'] -notmatch '(?:javascript|ecmascript)') { throw "Invalid JavaScript content type: $assetPath" }
                $web.web_entry = $asset.StatusCode
            } elseif ($assetPath -match '\.css$') {
                if ($asset.Headers['Content-Type'] -notmatch '^text/css(?:;|$)') { throw "Invalid stylesheet content type: $assetPath" }
                $web.web_stylesheet = $asset.StatusCode
            } elseif ($asset.Headers['Content-Type'] -match '^text/html(?:;|$)') {
                throw "Core returned HTML for a Web asset: $assetPath"
            }
        }
        [pscustomobject]$web | ConvertTo-Json -Compress
    }
    $services = Invoke-RestMethod "$base/config/services" -TimeoutSec 3
    $missing = @(@('asr', 'llm', 'tts') | Where-Object { !$services.$_.configured -or !$services.$_.api_key_set })
    $wakePhrases = @($speaker.wake_ack.phrases | Where-Object { $_ })
    $readyWakePhrases = @($wakePhrases | Where-Object { $_ -cin $mode.cue_readiness.ready_phrases })
    if ($PrepareWakeAck -and $speaker.wake_ack.enabled -and $wakePhrases.Count -and !$readyWakePhrases.Count) {
        Invoke-RestMethod "$base/mode/lx04-mate" -Method Put -ContentType 'application/json' `
            -Body '{"wake_ack":{"resynth":true}}' -TimeoutSec 10 | Out-Null
        $deadline = [Diagnostics.Stopwatch]::StartNew()
        do {
            Start-Sleep -Seconds 1
            $mode = Invoke-RestMethod "$base/mode" -TimeoutSec 3
            $readyWakePhrases = @($wakePhrases | Where-Object { $_ -cin $mode.cue_readiness.ready_phrases })
        } until ($readyWakePhrases.Count -or $mode.cue_readiness.last_synthesis -or $deadline.Elapsed.TotalSeconds -ge 55)
        if (!$readyWakePhrases.Count) { throw 'No wake acknowledgement clip became ready after regeneration' }
    }
    [pscustomobject]@{
        release = $Release
        kws = $speaker.kws.state
        endpoint = $speaker.mic.vad.endpoint.kind
        frames = $speaker.mic.vad.endpoint.stats.frames
        speaker_volume = $initialAudio.speaker
        gateway_volume = $initialGatewayAudio.volume
        gateway_muted = $initialGatewayAudio.muted
        wake_ack_enabled = $speaker.wake_ack.enabled
        wake_ack_phrase_count = $wakePhrases.Count
        wake_ack_ready_count = $readyWakePhrases.Count
        follow_window_enabled = $speaker.follow_window_enabled
        follow_window_ms = $speaker.follow_window_ms
        followup_credits = $speaker.followup_credits
        missing_cloud_configuration = $missing
    } | ConvertTo-Json -Compress
    if ($Preflight) { return }
    if ($WakeTrials) {
        $report = & "$PSScriptRoot/observe-wake.ps1" -AdbPath $AdbPath -Device $Device -Trials $WakeTrials -ManualTrials
        $wakeResult = $report | ConvertFrom-Json
        $gatewayVolumeCommands = $wakeResult.gateway_volume_commands
        Save-FieldReport $WakeReport $report
        return
    }
    if (!$WakeOnly -and $missing.Count) { throw "Missing cloud configuration: $($missing -join ', ')" }
    if ($RequireFollowUp -and ($speaker.follow_window_enabled -ne $true -or
        ($null -ne $speaker.followup_credits -and $speaker.followup_credits -le 0))) {
        throw 'LX04 follow-up mode is disabled or has no follow-up credits. Enable it before testing.'
    }
    $before = @((Invoke-RestMethod "$base/voice/log" -TimeoutSec 3).events | Sort-Object seq)
    $lastEvent = $before | Select-Object -Last 1
    if ($DialogReport) {
        if (!$lastEvent.core_epoch) { throw 'No Core event baseline for the dialog report' }
        $dialogBaseline = New-TemporaryFile
        [pscustomobject]@{ device = $Device; core_epoch = $lastEvent.core_epoch; after_sequence = $lastEvent.seq } |
            ConvertTo-Json -Compress | Set-Content -LiteralPath $dialogBaseline.FullName -Encoding utf8
    }
    $seen = [Collections.Generic.HashSet[long]]::new()
    foreach ($event in $before) { $null = $seen.Add([long]$event.seq) }
    $events = [Collections.Generic.List[object]]::new()
    $wakeEvents = @('keyword_source','keyword_wake','kws_bare_wake_confirmed','asr_wake_admitted','mic_ignored_unwoken',
        'wake_ack_after_keyword_window','wake_ack_played','mic_wake_echo_in_window','kws_wake_rejected_by_asr','kws_suspect_wake_dropped')
    if ($WakeOnly) {
        Write-Output "READY $Seconds seconds. Say only the wake word when prompted."
    } elseif ($RequireOneShot) {
        Write-Output "READY $Seconds seconds. Say 你好高达 and a complete question in one breath."
    } else {
        Write-Output "READY $Seconds seconds. Say 你好高达, pause briefly, then ask a complete question."
    }
    if ($RequireFollowUp) { Write-Output 'After the first answer ends, ask the next question without saying the wake word.' }
    $firstMic = $speaker.mic
    $firstKws = $speaker.kws
    $peakMicDb = $null
    $elapsed = [Diagnostics.Stopwatch]::StartNew()
    $previous = $null
    $answers = @()
    $followUp = $oneShot = $null
    while ($elapsed.Elapsed.TotalSeconds -lt $Seconds) {
        $mode = Invoke-RestMethod "$base/mode" -TimeoutSec 3
        $speaker = $mode.devices | Where-Object device -eq 'lx04-mate'
        $counters = $speaker.mic.counters
        $level = $speaker.mic.levels.max_db
        if ($null -ne $level -and ($null -eq $peakMicDb -or $level -gt $peakMicDb)) {
            $peakMicDb = $level
        }
        $sample = [pscustomobject]@{
            activity = $speaker.activity
            speech_started = $counters.speech_started
            quiet_closes = $counters.close_quiet
            asr_inflight = $counters.asr_inflight
            asr_failed = $counters.asr_failed
        } | ConvertTo-Json -Compress
        if ($sample -ne $previous) { Write-Output $sample; $previous = $sample }
        $recent = @((Invoke-RestMethod "$base/voice/log" -TimeoutSec 3).events | Sort-Object seq)
        if ($lastEvent -and (!$recent.Count -or $recent[-1].core_epoch -ne $lastEvent.core_epoch)) {
            throw 'Core restarted during the field window'
        }
        # /voice/log exports at most 100 events. A full page must overlap the last poll.
        if ($recent.Count -ge 100 -and (!$lastEvent -or $lastEvent.seq -notin $recent.seq)) {
            throw 'Voice log rolled over between polls; field evidence is incomplete'
        }
        foreach ($event in $recent) {
            if (!$seen.Add([long]$event.seq)) { continue }
            if ($event.device -ne 'lx04-mate' -and $event.kind -notin 'play_stage','stop_stage') { continue }
            $events.Add($event)
            if ($event.kind -eq 'volume_set') {
                $gatewayVolumeCommands++
                $event | Select-Object seq,ts_ms,kind,value | ConvertTo-Json -Compress
            }
            if ($event.kind -in $wakeEvents) {
                $event | Select-Object seq,ts_ms,kind,provenance,rms_dbfs,kws_tier,wake_dur_ms,max_gap_ms,l2_passed,self_heard,ack,via,reason |
                    ConvertTo-Json -Depth 4 -Compress
            }
        }
        if ($recent.Count) { $lastEvent = $recent[-1] }
        if ($WakeOnly) {
            Start-Sleep -Seconds 1
            continue
        }
        $answers = @(foreach ($streamed in ($events | Where-Object { $_.kind -eq 'tts_streamed' -and $_.chunks -gt 0 -and $_.play } | Sort-Object seq)) {
            $receipt = $events | Where-Object {
                $_.kind -eq 'play_finished' -and $_.seq -gt $streamed.seq -and $_.play_id -ceq $streamed.play -and
                    ($_.played_ms -gt 0 -or $_.consumed_ms -gt 0)
            } | Select-Object -First 1
            if ($receipt) {
                [pscustomobject]@{
                    play_id = $streamed.play
                    chunks = $streamed.chunks
                    streamed_seq = $streamed.seq
                    finished_seq = $receipt.seq
                    played_ms = $receipt.played_ms
                    consumed_ms = $receipt.consumed_ms
                    progress_basis = $receipt.progress_basis
                }
            }
        })
        if ($RequireOneShot -and $answers.Count) {
            foreach ($answer in $answers) {
                $request = $events | Where-Object { $_.kind -eq 'request_started' -and $_.seq -lt $answer.streamed_seq } | Select-Object -Last 1
                $wake = $events | Where-Object { $_.kind -in 'keyword_wake','asr_wake_admitted' -and $_.seq -lt $request.seq } | Select-Object -Last 1
                $admission = $events | Where-Object {
                    $_.kind -eq 'kws_oneshot_sliced_admitted' -and $_.seq -gt $wake.seq -and $_.seq -lt $request.seq
                } | Select-Object -Last 1
                $transfer = $events | Where-Object {
                    $_.kind -eq 'wake_capture_transferred' -and $_.seq -lt $wake.seq -and $_.input_id -eq $admission.input_id
                } | Select-Object -Last 1
                if ($wake.kind -eq 'keyword_wake' -and $admission.input_id -and $transfer -and
                    !$($events | Where-Object { $_.kind -eq 'request_started' -and $_.seq -gt $wake.seq -and $_.seq -lt $request.seq })) {
                    $oneShot = [pscustomobject]@{ local_wake_seq = $wake.seq; admitted_seq = $admission.seq; request_seq = $request.seq; play_id = $answer.play_id }
                    break
                }
            }
            if ($oneShot) { break }
        }
        if ($StopAfterAnswer -and $answers.Count) { break }
        if ($RequireFollowUp -and $answers.Count -ge 2) {
            $first = $answers[0]
            $second = $answers[1]
            $firstRequest = $events | Where-Object {
                $_.kind -eq 'request_started' -and $_.seq -lt $first.streamed_seq
            } | Sort-Object seq | Select-Object -Last 1
            $firstWake = $events | Where-Object {
                $_.kind -in 'keyword_wake','asr_wake_admitted' -and $_.seq -lt $firstRequest.seq
            } | Sort-Object seq | Select-Object -Last 1
            $between = @($events | Where-Object { $_.seq -gt $first.finished_seq -and $_.seq -lt $second.streamed_seq })
            $admission = $between | Where-Object {
                $_.kind -eq 'participation_decision' -and $_.decision -eq 'admit' -and $_.reason -eq 'follow_window'
            } | Select-Object -First 1
            $request = $between | Where-Object { $_.kind -eq 'request_started' -and $_.seq -gt $admission.seq } | Select-Object -First 1
            $rewake = $between | Where-Object { $_.kind -in 'keyword_wake','asr_wake_admitted' } | Select-Object -First 1
            if ($firstWake.kind -eq 'keyword_wake' -and $admission -and $request -and !$rewake -and $first.play_id -cne $second.play_id) {
                $followUp = [pscustomobject]@{ local_wake_seq = $firstWake.seq; first_request_seq = $firstRequest.seq; admitted_seq = $admission.seq; request_seq = $request.seq; play_id = $second.play_id }
                break
            }
        }
        Start-Sleep -Seconds 1
    }
    $audioRows = @(Invoke-Lx04Adb shell "grep -E '^LX04 AAudio (input (interrupted )?frames=|output samples=|(input|output) [0-9]+Hz)|^\[aec\] LX04: two cancellers' /data/adb/lx04-mate/gateway.log || :")
    [pscustomobject]@{ audio_counters = $audioRows } | ConvertTo-Json -Compress
    if ($WakeOnly) {
        [pscustomobject]@{
            capture_frames_delta = $speaker.mic.vad.endpoint.stats.frames - $firstMic.vad.endpoint.stats.frames
            speech_frames_delta = $speaker.mic.vad.endpoint.stats.speech_frames - $firstMic.vad.endpoint.stats.speech_frames
            segments_delta = $speaker.mic.counters.segments - $firstMic.counters.segments
            local_wakes_delta = $speaker.kws.wakes - $firstKws.wakes
            max_recent_core_level_dbfs = $peakMicDb
        } | ConvertTo-Json -Compress
        $timeline = @($events | Sort-Object seq)
        $attempts = @($timeline | Where-Object kind -eq 'keyword_wake')
        for ($i = 0; $i -lt $attempts.Count; $i++) {
            $wake = $attempts[$i]
            $nextWake = if ($i + 1 -lt $attempts.Count) { $attempts[$i + 1] }
            $afterWake = @($timeline | Where-Object {
                $_.seq -gt $wake.seq -and (!$nextWake -or $_.seq -lt $nextWake.seq)
            })
            $submitted = $afterWake | Where-Object { $_.kind -eq 'wake_ack' -and $_.phrase -and !$_.skipped } | Select-Object -First 1
            $settled = $afterWake | Where-Object {
                $submitted -and $_.seq -gt $submitted.seq -and $_.kind -eq 'wake_ack_after_keyword_window'
            } | Select-Object -First 1
            [pscustomobject]@{
                local_wake_seq = $wake.seq
                cue_submitted_ms = if ($submitted) { $submitted.ts_ms - $wake.ts_ms }
                cue_finished_ms = if ($settled.ack -eq 'finished') { $settled.ts_ms - $wake.ts_ms }
                cue_outcome = $settled.ack
                cue_path = $settled.via
            } | ConvertTo-Json -Compress
        }
        return
    }
    # A canceled stream can report its play ID without ever emitting tts_streamed.
    $streamKinds = @('tts_streamed','tts_stream_closed_for_tools','tts_stream_closed_at_turn_end','tts_stream_cut_on_error')
    $playIds = @($events | Where-Object { $_.device -eq 'lx04-mate' -and $_.kind -in $streamKinds -and $_.play } | ForEach-Object { $_.play })
    $playIds += @($events | Where-Object { $_.device -eq 'lx04-mate' -and $_.kind -eq 'stopped_locally' -and $_.task_id } | ForEach-Object { $_.task_id })
    $events = @($events | Where-Object { $_.kind -notin 'play_stage','stop_stage' -or $_.play_id -cin $playIds })
    $summaryKinds = $wakeEvents + @('participation_decision','mic_segment_closed','mic_transcript_source','request_started',
        'wake_capture_transferred','kws_oneshot_sliced_admitted','keyword_stop','reflex_stop','play_stage','play_finished','stopped_locally','stop_stage') + $streamKinds
    $events | Sort-Object seq | Where-Object { $_.kind -in $summaryKinds } |
        Select-Object seq,ts_ms,kind,decision,outcome,reason,ack,via,provenance,rms_dbfs,kws_tier,wake_dur_ms,max_gap_ms,l2_passed,duration_ms,close_reason,play,play_id,task_id,stage,stop_outcome,chunks,played_ms,consumed_ms,progress_basis |
        ConvertTo-Json -Depth 4 -Compress
    [pscustomobject]@{
        streamed_answer = $answers | Select-Object -First 1
        streamed_answers = $answers
        follow_up = $followUp
        one_shot = $oneShot
    } | ConvertTo-Json -Depth 4 -Compress
    if ($RequireFollowUp -and !$followUp) { throw 'No local wake and follow-window request with two matching playback completions within the field window' }
    if ($RequireOneShot -and !$oneShot) { throw 'No locally transferred one-shot command with completed streamed playback' }
    if ($StopAfterAnswer -and !$answers.Count) { throw 'No streamed answer with a matching device completion within the field window' }
} finally {
    try {
        if ($dialogBaseline) {
            try {
                $report = & "$PSScriptRoot/observe-dialog.ps1" -AdbPath $AdbPath -Device $Device `
                    -Baseline $dialogBaseline.FullName -IncludeAsrHttp
                Save-FieldReport $DialogReport $report
            } catch {
                $dialogReportError = $_
                Write-Warning "Could not save dialog report. $($_.Exception.Message)"
            } finally { Remove-Item -LiteralPath $dialogBaseline.FullName -ErrorAction SilentlyContinue }
        }
        if ($selected -and $RequireVpm) {
            $vpmLog = @(Get-VpmLog)
            $vpmReady = [bool]($vpmLog -match $vpmCheckpointPattern)
            $vpmFallback = [bool]($vpmLog -match 'worker stalled or exited|cannot start worker')
            [pscustomobject]@{
                vpm_ready = $vpmReady
                vpm_fallback = $vpmFallback
                vpm_checkpoints = @($vpmLog -match '\[vpm\] submitted=')
            } | ConvertTo-Json -Compress
        }
    } finally {
        try {
            if ($activationAttempted) {
                $restoreRelease = "$ctl stop && $ctl activate $oldRelease"
                try {
                    Invoke-Lx04Adb shell $restoreRelease
                } catch {
                    Start-Sleep -Seconds 1
                    Invoke-Lx04Adb shell $restoreRelease
                }
            }
            if ($restoreRunning) { Invoke-Lx04Adb shell "$ctl start" }
        } finally { Invoke-Lx04Adb forward --remove "tcp:$port" }
    }
    $finalStatus = Invoke-Lx04Adb shell "$ctl status"
    $finalAudio = Get-MediaVolumeSnapshot
    $finalGatewayAudio = Get-GatewayAudioSnapshot
    $gatewayAudioAvailable = $null -ne $initialGatewayAudio -and $null -ne $finalGatewayAudio
    $gatewayAudioPresenceChanged = ($null -eq $initialGatewayAudio) -ne ($null -eq $finalGatewayAudio)
    $gatewayAudioMatch = if ($gatewayAudioAvailable) {
        $initialGatewayAudio.volume -eq $finalGatewayAudio.volume -and
            $initialGatewayAudio.muted -eq $finalGatewayAudio.muted
    } elseif ($gatewayAudioPresenceChanged) { $false }
    $finalPids = Get-XiaoNexusPids
    $finalStockPid = Invoke-Lx04Adb shell 'pidof MiVpmService'
    $statusMatch = (($finalStatus -replace '^running=\d+$','running') -join "`n") -ceq
        (($initial -replace '^running=\d+$','running') -join "`n")
    $volumeLogAvailable = $initialAudio.event_log_available -and $finalAudio.event_log_available
    $newMediaCommands = @($finalAudio.media_commands | Where-Object { $_ -cnotin $initialAudio.media_commands })
    $newDefaultAdjustments = @($finalAudio.default_stream_adjustments | Where-Object { $_ -cnotin $initialAudio.default_stream_adjustments })
    [pscustomobject]@{
        mate_status_match = $statusMatch
        speaker_volume_before = $initialAudio.speaker
        speaker_volume_after = $finalAudio.speaker
        media_volume_log_available = $volumeLogAvailable
        gateway_volume_before = $initialGatewayAudio.volume
        gateway_volume_after = $finalGatewayAudio.volume
        gateway_muted_before = $initialGatewayAudio.muted
        gateway_muted_after = $finalGatewayAudio.muted
        gateway_audio_state_available = $gatewayAudioAvailable
        gateway_audio_state_match = $gatewayAudioMatch
        gateway_volume_commands = $gatewayVolumeCommands
        media_volume_commands = $newMediaCommands.Count
        default_stream_volume_adjustments = $newDefaultAdjustments.Count
        xiaonexus_pid_match = ($finalPids -eq $pids)
        stock_voice_pid_match = ($finalStockPid -eq $stockPid)
    } | ConvertTo-Json -Compress
    if (!$statusMatch -or $finalAudio.speaker -ne $initialAudio.speaker -or $finalPids -ne $pids -or $finalStockPid -ne $stockPid) {
        throw 'Mate status, speaker volume, stock voice or XiaoNexus PIDs differed after the field window'
    }
    if ($selected -and $RequireVpm -and (!$vpmReady -or $vpmFallback)) { throw 'VPM did not deliver enhanced audio throughout the field window' }
    if (!$volumeLogAvailable) { throw 'Android volume event log is unavailable after the field window' }
    if ($newMediaCommands.Count) { throw 'Android recorded a media-volume command during the field window' }
    if ($gatewayVolumeCommands) { throw 'Mate recorded a gateway-volume command during the field window' }
    if ($gatewayAudioMatch -eq $false) { throw 'Persisted Mate gateway audio state differed after the field window' }
    if ($newDefaultAdjustments.Count) {
        Write-Warning 'Android logged a default-stream volume adjustment. Review the target stream before accepting fixed volume.'
    }
}
if ($dialogReportError) { throw $dialogReportError }
