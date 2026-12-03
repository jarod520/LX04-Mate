param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [string]$Baseline,
    [switch]$IncludeAsrHttp
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE) { throw "ADB failed with exit code $LASTEXITCODE" }
}

$port = (Invoke-Device forward tcp:0 tcp:31889).Trim()
if ($port -notmatch '^\d+$') { throw 'Cannot establish ADB forwarding' }
try {
    $base = "http://127.0.0.1:$port/api/v0"
    $speaker = (Invoke-RestMethod "$base/mode" -TimeoutSec 8).devices | Where-Object device -eq 'lx04-mate'
    if ($speaker.kws.state -ne 'running') { throw 'The LX04 keyword spotter is not ready' }
    $events = @((Invoke-RestMethod "$base/voice/log" -TimeoutSec 8).events | Sort-Object seq)
    if (!$events.Count -or !$events[-1].core_epoch) { throw 'No Core event baseline' }
    $latest = $events[-1]
    if (!$Baseline) {
        $endpoint = $speaker.mic.vad.endpoint
        [pscustomobject]@{
            device = $Device
            core_epoch = $latest.core_epoch
            after_sequence = $latest.seq
            kws_state = $speaker.kws.state
            endpoint_kind = $endpoint.kind
            endpoint_frames = $endpoint.stats.frames
        } | ConvertTo-Json -Compress
        return
    }

    $start = Get-Content -LiteralPath $Baseline -Raw | ConvertFrom-Json
    if ($start.device -ne $Device -or $start.core_epoch -ne $latest.core_epoch) {
        throw 'Device or Core changed since the baseline'
    }
    $after = [long]$start.after_sequence
    $end = [long]$latest.seq
    if ($after -lt 0 -or $after -gt $end) { throw 'Invalid baseline sequence' }
    $source = 'recent'
    if ($events[0].seq -gt ($after + 1)) {
        $epoch = [long]$latest.core_epoch
        $limit = [math]::Min(20000, $end - $after)
        if ($end - $after -gt $limit) { throw 'Event window exceeds journal export limit' }
        $journal = Invoke-RestMethod "$base/voice/events?since_seq=$after&since_epoch=$epoch&limit=$limit" -TimeoutSec 25
        if ($journal.epoch -ne $epoch) { throw 'Core restarted during journal export' }
        $events = @($journal.events | Sort-Object seq)
        $source = 'journal'
    }
    $rows = @($events | Where-Object { $_.seq -gt $after -and $_.seq -le $end })
    $expected = $after + 1
    foreach ($row in $rows) {
        if ($row.seq -ne $expected -or $row.core_epoch -ne $latest.core_epoch) {
            throw "Event window has a gap at sequence $expected"
        }
        $expected++
    }
    if ($expected -ne ($end + 1)) { throw "Event window ends before sequence $end" }
    $target = @($rows | Where-Object device -eq 'lx04-mate')
    $requests = @($target | Where-Object kind -eq 'request_started')
    $transcripts = @($target | Where-Object kind -eq 'mic_transcript_source')
    $closed = @($target | Where-Object kind -eq 'mic_segment_closed' | ForEach-Object {
        @{ event = $_; identity = if ($_.ticket) { $_.ticket | ConvertTo-Json -Depth 30 -Compress } }
    })
    function Find-ClosedSegment($transcript) {
        if (!$transcript.ticket) { return }
        $key = $transcript.ticket | ConvertTo-Json -Depth 30 -Compress
        $matches = @($closed | Where-Object { $_.event.seq -lt $transcript.seq -and $_.identity -ceq $key })
        if ($matches.Count -eq 1) { $matches[0].event }
    }
    # Keep milestones for missed turns without exporting recognition text or audio.
    $captureKinds = @('mic_speech_started', 'mic_segment_closed', 'kws_bare_wake_confirmed',
        'mic_asr_skipped', 'mic_transcript_source', 'mic_segment_empty', 'mic_asr_failed',
        'stale_context_transcript_rejected', 'mic_input_result_rejected', 'mic_ignored_unwoken',
        'mic_followup_gated_by_media', 'mic_suppressed_self_echo', 'mic_segment_was_own_cue',
        'barge_in_tail_only_segment_dropped', 'participation_decision')
    $captureEvents = foreach ($event in $target) {
        if ($event.kind -notin $captureKinds) { continue }
        $segment = if ($event.kind -eq 'mic_transcript_source') { Find-ClosedSegment $event }
        [pscustomobject]@{
            seq = $event.seq
            ts_ms = $event.ts_ms
            kind = $event.kind
            input_id = $event.input_id
            close_seq = $segment.seq
            close_reason = $event.close_reason
            outcome = $event.outcome
            decision = $event.decision
            reason = if ($event.kind -eq 'participation_decision') { $event.reason }
        }
    }
    $httpRows = @()
    if ($IncludeAsrHttp) {
        $httpRows = @(Invoke-Device shell 'grep -F "mic_asr{" /data/adb/lx04-mate/core.log || :' | ForEach-Object {
            $line = $_ -replace '\x1b\[[0-9;]*m', ''
            if ($line -cmatch '^(?<ts>\S+)\s+INFO\s+mic_asr\{device=lx04-mate input_id=(?<id>\d+)\}:\s+hm_core::speech:\s+ASR (?<message>.*)$') {
                [pscustomobject]@{
                    ts_ms = [DateTimeOffset]::Parse($Matches.ts).ToUnixTimeMilliseconds()
                    input_id = [long]$Matches.id
                    message = $Matches.message
                }
            }
        })
    }
    function Find-AsrHttpTiming($segment, $terminal) {
        if (!$segment -or !$terminal.input_id) { return }
        $records = @($httpRows | Where-Object {
            $_.input_id -eq $terminal.input_id -and $_.ts_ms -ge $segment.ts_ms -and $_.ts_ms -le $terminal.ts_ms
        })
        $starts = @($records | Where-Object message -ceq 'HTTP request started')
        if ($starts.Count -ne 1) { return }
        $results = @($records | Where-Object {
            $_.ts_ms -ge $starts[0].ts_ms -and $_.message -cmatch '^(response timing|error response timing|request failed before response headers)\b'
        })
        if ($results.Count -gt 1) { return }
        $result = $results[0].message
        [pscustomobject]@{
            close_to_http_start_ms = $starts[0].ts_ms - $segment.ts_ms
            response_headers_ms = if ($result -cmatch '\bresponse_headers_ms=(\d+)') { [long]$Matches[1] }
            body_ms = if ($result -cmatch '\bbody(?:_and_decode)?_ms=(\d+)') { [long]$Matches[1] }
            failure_before_headers_ms = if ($result -cmatch '^request failed before response headers elapsed_ms=(\d+)') { [long]$Matches[1] }
        }
    }
    $failures = foreach ($failure in ($target | Where-Object kind -eq 'mic_asr_failed')) {
        $transcript = @($transcripts | Where-Object {
            $_.input_id -eq $failure.input_id -and $_.outcome -eq 'failed' -and $_.seq -lt $failure.seq
        })
        $segment = if ($transcript.Count -eq 1) { Find-ClosedSegment $transcript[0] }
        [pscustomobject]@{
            seq = $failure.seq
            input_id = $failure.input_id
            asr_http = if ($IncludeAsrHttp) { Find-AsrHttpTiming $segment $failure }
            close_seq = $segment.seq
            close_reason = $segment.close_reason
            endpoint_quiet_audio_ms = $segment.endpoint_quiet_audio_ms
            closing_gateway_frame_ts_ms = $segment.closing_gateway_frame_ts_ms
            gateway_frame_to_close_ms = if ($segment.closing_gateway_frame_ts_ms -gt 0 -and
                $segment.closing_gateway_frame_ts_ms -le $segment.ts_ms) {
                $segment.ts_ms - $segment.closing_gateway_frame_ts_ms
            }
            close_to_failure_ms = if ($segment) { $failure.ts_ms - $segment.ts_ms }
            reason = if ($failure.error -match '^input recognition deadline expired$') { 'core_recognition_deadline' }
                     elseif ($failure.error -match 'timed out|timeout') { 'timeout' }
                     else { 'other' }
        }
    }
    $previousTurn = $null
    $turns = foreach ($request in $requests) {
        $previous = ($requests | Where-Object seq -lt $request.seq | Select-Object -Last 1).seq
        $next = ($requests | Where-Object seq -gt $request.seq | Select-Object -First 1).seq
        $inputs = @($transcripts | Where-Object {
            $_.seq -lt $request.seq -and $_.seq -gt $previous -and
            $_.ts_ms -ge ($request.ts_ms - 250) -and $_.ts_ms -le $request.ts_ms
        })
        $recognized = if ($inputs.Count -eq 1 -and $inputs[0].outcome -eq 'ok') { $inputs[0] }
        $segment = Find-ClosedSegment $recognized
        $turnEnd = @($target | Where-Object {
            $_.kind -eq 'turn_end' -and $_.seq -gt $request.seq -and (!$next -or $_.seq -lt $next) -and
            $_.timeline -and [math]::Abs($_.ts_ms - $_.timeline.turn_ms - $request.ts_ms) -le 250
        })
        $task = if ($turnEnd.Count -eq 1) { $turnEnd[0].task }
        $playIds = @(if ($task) {
            $target | Where-Object {
                $_.task -eq $task -and (($_.kind -eq 'tts_streamed' -and $_.play) -or
                    ($_.kind -eq 'tts_played' -and $_.delivery_kind -eq 'answer' -and $_.play_id))
            } | ForEach-Object {
                if ($_.kind -eq 'tts_streamed') { $_.play } else { $_.play_id }
            } | Select-Object -Unique
        })
        $firstPlay = $playIds[0]
        $firstStream = @(if ($firstPlay) {
            $target | Where-Object {
                $_.kind -eq 'tts_streamed' -and $_.task -eq $task -and $_.play -ceq $firstPlay
            }
        })
        $accepted = if ($firstPlay) {
            $rows | Where-Object { $_.kind -eq 'play_stage' -and $_.stage -eq 'accepted' -and $_.play_id -eq $firstPlay } |
                Select-Object -First 1
        }
        $finishTimes = @(foreach ($playId in $playIds) {
            $finish = $target | Where-Object {
                $_.kind -eq 'play_finished' -and $_.seq -gt $request.seq -and $_.play_id -ceq $playId
            } | Select-Object -First 1
            if ($finish) { $finish.ts_ms }
        })
        $finishedMs = if ($playIds.Count -gt 0 -and $finishTimes.Count -eq $playIds.Count) {
            [long]($finishTimes | Measure-Object -Maximum).Maximum
        }
        $gapMs = if ($segment -and $previousTurn.finished_ms -and $request.request.kind -eq 'Followup' -and
            $request.request.generation -eq $previousTurn.generation -and
            $request.request.request_id -eq ($previousTurn.request_id + 1)) {
            $segment.ts_ms - $previousTurn.finished_ms
        }
        $previousTurn = @{
            generation = $request.request.generation
            request_id = $request.request.request_id
            finished_ms = $finishedMs
        }
        $timeline = if ($task) { $turnEnd[0].timeline }
        # The turn timeline is relative to the start of Core processing.
        $turnStartMs = if ($null -ne $timeline.turn_ms) { $turnEnd[0].ts_ms - $timeline.turn_ms }
        $answerSubmittedMs = if ($null -ne $turnStartMs -and $null -ne $timeline.first_audio_ms) {
            $turnStartMs + $timeline.first_audio_ms
        }
        [pscustomobject]@{
            kind = $request.request.kind
            request_seq = $request.seq
            request_ms = $request.ts_ms
            close_seq = $segment.seq
            close_ms = $segment.ts_ms
            close_reason = $segment.close_reason
            endpoint_quiet_audio_ms = $segment.endpoint_quiet_audio_ms
            closing_gateway_frame_ts_ms = $segment.closing_gateway_frame_ts_ms
            gateway_frame_to_close_ms = if ($segment.closing_gateway_frame_ts_ms -gt 0 -and
                $segment.closing_gateway_frame_ts_ms -le $segment.ts_ms) {
                $segment.ts_ms - $segment.closing_gateway_frame_ts_ms
            }
            input_id = $recognized.input_id
            asr_result_ms = $recognized.ts_ms
            asr_http = if ($IncludeAsrHttp) { Find-AsrHttpTiming $segment $recognized }
            close_to_asr_ms = if ($segment) { $recognized.ts_ms - $segment.ts_ms }
            asr_to_request_ms = if ($recognized) { $request.ts_ms - $recognized.ts_ms }
            llm_first_byte_ms = $timeline.first_byte_ms
            turn_to_answer_submitted_ms = $timeline.first_audio_ms
            llm_first_byte_to_answer_submitted_ms = if ($null -ne $timeline.first_byte_ms -and
                $null -ne $timeline.first_audio_ms -and $timeline.first_audio_ms -ge $timeline.first_byte_ms) {
                $timeline.first_audio_ms - $timeline.first_byte_ms
            }
            tts_first_chunk_forward_ms = if ($firstStream.Count -eq 1) { $firstStream[0].first_chunk_ms }
            estimated_answer_submitted_ms = $answerSubmittedMs
            estimated_submit_to_answer_accepted_ms = if ($accepted -and $null -ne $answerSubmittedMs -and
                $accepted.ts_ms -ge $answerSubmittedMs) {
                $accepted.ts_ms - $answerSubmittedMs
            }
            request_to_answer_accepted_ms = if ($accepted) { $accepted.ts_ms - $request.ts_ms }
            close_to_answer_accepted_ms = if ($segment -and $accepted) { $accepted.ts_ms - $segment.ts_ms }
            answer_accepted_ms = $accepted.ts_ms
            answer_finished_ms = $finishedMs
            previous_answer_finished_to_close_ms = $gapMs
        }
    }
    [pscustomobject]@{
        device = $Device
        core_epoch = $latest.core_epoch
        after_sequence = $start.after_sequence
        end_sequence = $latest.seq
        event_source = $source
        wake_sequences = @($target | Where-Object kind -eq 'keyword_wake' | ForEach-Object seq)
        wake_events = @($target | Where-Object kind -eq 'keyword_wake' | Select-Object seq, ts_ms)
        capture_events = @($captureEvents | Where-Object { $null -ne $_ })
        asr_failures = @($failures | Where-Object { $null -ne $_ })
        unwoken_sequences = @($target | Where-Object kind -eq 'mic_ignored_unwoken' | ForEach-Object seq)
        requests = @($turns | Where-Object { $null -ne $_ })
    } | ConvertTo-Json -Depth 6
} finally {
    Invoke-Device forward --remove "tcp:$port"
}
