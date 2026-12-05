param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [long]$AfterSequence,
    [long]$CoreEpoch,
    [ValidateRange(1,20)][int]$Trials,
    [ValidateRange(15,90)][int]$WindowSeconds = 15,
    [switch]$ManualTrials
)
$ErrorActionPreference = 'Stop'
if ($PSBoundParameters.ContainsKey('AfterSequence') -ne $PSBoundParameters.ContainsKey('CoreEpoch')) {
    throw 'Pass both AfterSequence and CoreEpoch from the same initial snapshot'
}
if ($Trials -and $PSBoundParameters.ContainsKey('AfterSequence')) {
    throw 'Use either Trials or a saved sequence and epoch'
}
if ($ManualTrials -and !$Trials) { throw 'ManualTrials requires Trials' }
$kinds = 'mic_speech_started','mic_segment_closed','mic_transcript_source','mic_ignored_unwoken','keyword_source',
    'keyword_wake','keyword_ignored','asr_wake_admitted','kws_bare_wake_confirmed',
    'kws_suspect_wake_dropped','wake_ack','wake_ack_settled','wake_ack_after_keyword_window','play_finished','volume_set'
function Select-WakeEvents($events, [long]$after) {
    $events | Where-Object {
        $_.seq -gt $after -and $_.device -eq 'lx04-mate' -and $_.kind -in $kinds
    } | Select-Object seq,ts_ms,kind,reason,outcome,close_reason,duration_ms,played_ms,rms_dbfs,
        keyword,provenance,fed_ms,lag_ms,kws_tier,wake_dur_ms,max_gap_ms,l2_passed,self_heard,play_id,
        pre_wake_speech_ms,wake_level_delta_db,open_speech_elapsed_ms,phrase,skipped,ack,via
}
function Measure-WakeTrial($events) {
    $verified = @($events | Where-Object {
        $_.kind -eq 'keyword_source' -and $_.kws_tier -eq 'real' -and $_.l2_passed -eq $true
    })
    $decisions = @($events | Where-Object { $_.kind -in 'keyword_wake','keyword_ignored' })
    $segmentDrops = @($events | Where-Object {
        $_.kind -eq 'kws_suspect_wake_dropped' -and $_.reason -eq 'mid_segment_wake_trigger'
    })
    foreach ($candidate in $verified) {
        $related = @()
        if ($null -ne $candidate.fed_ms -and $candidate.keyword) {
            $sameKey = @($verified | Where-Object {
                $_.keyword -ceq $candidate.keyword -and $_.fed_ms -eq $candidate.fed_ms
            })
            if ($sameKey.Count -eq 1) {
                $related = @($decisions | Where-Object {
                    $_.seq -gt $candidate.seq -and $_.keyword -ceq $candidate.keyword -and
                    $_.fed_ms -eq $candidate.fed_ms
                })
            }
        }
        # This drop event has no fed_ms. Only associate an adjacent matching source.
        if ($candidate.keyword -and $null -ne $candidate.lag_ms -and $null -ne $candidate.wake_dur_ms) {
            $related += @($segmentDrops | Where-Object {
                $_.seq -eq ($candidate.seq + 1) -and $_.keyword -ceq $candidate.keyword -and
                $_.lag_ms -eq $candidate.lag_ms -and $_.wake_dur_ms -eq $candidate.wake_dur_ms
            })
        }
        $decision = if ($related.Count -eq 1) { $related[0] }
        [pscustomobject]@{
            candidate_sequence = $candidate.seq
            fed_ms = $candidate.fed_ms
            provenance = $candidate.provenance
            decision_sequence = $decision.seq
            decision = $decision.kind
            reason = $decision.reason
        }
    }
}
function Measure-WakeStages($events) {
    $sources = @($events | Where-Object kind -eq 'keyword_source')
    $segments = @($events | Where-Object kind -eq 'mic_segment_closed')
    $transcripts = @($events | Where-Object kind -eq 'mic_transcript_source')
    [pscustomobject]@{
        candidates_received_by_core = $sources.Count
        candidates_with_l2_pass = @($sources | Where-Object l2_passed -eq $true).Count
        mid_segment_drops = @($events | Where-Object {
            $_.kind -eq 'kws_suspect_wake_dropped' -and $_.reason -eq 'mid_segment_wake_trigger'
        }).Count
        speech_starts = @($events | Where-Object kind -eq 'mic_speech_started').Count
        segments_closed = $segments.Count
        segments_at_cap = @($segments | Where-Object close_reason -eq 'cap').Count
        segment_duration_ms = @($segments | ForEach-Object { $_.duration_ms })
        transcripts_ok = @($transcripts | Where-Object outcome -eq 'ok').Count
        transcripts_empty = @($transcripts | Where-Object outcome -eq 'empty').Count
        transcripts_failed = @($transcripts | Where-Object outcome -eq 'failed').Count
        ignored_unwoken = @($events | Where-Object kind -eq 'mic_ignored_unwoken').Count
        keyword_wakes = @($events | Where-Object kind -eq 'keyword_wake').Count
        asr_fallback_wakes = @($events | Where-Object kind -eq 'asr_wake_admitted').Count
    }
}
function Select-CompletedCue($events, [long]$after) {
    foreach ($completion in ($events | Where-Object {
        $_.seq -gt $after -and $_.kind -eq 'wake_ack_settled' -and $_.outcome -eq 'finished' -and $_.phrase
    })) {
        # The deployed Core reports the phrase here without an ID. Include
        # pre-trial submissions and leave repeated phrases unattributed when ambiguous.
        $submissions = @($events | Where-Object {
            $_.kind -eq 'wake_ack' -and !$_.skipped -and $_.phrase -ceq $completion.phrase -and
            $_.seq -lt $completion.seq -and $_.ts_ms -le $completion.ts_ms -and
            $_.ts_ms -ge $completion.ts_ms - 3000
        })
        if ($submissions.Count -eq 1 -and $submissions[0].seq -gt $after) {
            $submitted = $submissions[0]
            [pscustomobject]@{
                submitted_sequence = $submitted.seq
                completed_sequence = $completion.seq
                submit_to_complete_ms = [long]$completion.ts_ms - [long]$submitted.ts_ms
            }
        }
    }
}
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE) { throw "ADB failed with exit code $LASTEXITCODE" }
}
$port = (Invoke-Device forward tcp:0 tcp:31889).Trim()
if ($port -notmatch '^\d+$') { throw 'Cannot establish ADB forwarding' }
try {
    $base = "http://127.0.0.1:$port/api/v0"
    $speaker = (Invoke-RestMethod "$base/mode" -TimeoutSec 8).devices | Where-Object device -eq 'lx04-mate'
    if ($speaker.kws.state -ne 'running') { throw 'The installed Mate keyword spotter is not ready' }
    $events = @((Invoke-RestMethod "$base/voice/log" -TimeoutSec 8).events | Sort-Object seq)
    if (!$events.Count -or !$events[-1].core_epoch) { throw 'No Core event baseline is available' }
    $latest = $events[-1]
    $result = [ordered]@{
        device = $Device
        current_sequence = $latest.seq
        core_epoch = $latest.core_epoch
        threshold = $speaker.kws.threshold
        score = $speaker.kws.score
    }
    if ($Trials) {
        if ($speaker.follow_window_enabled -and ($speaker.follow_window_ms + 4000) -gt ($WindowSeconds * 1000)) {
            throw 'Increase WindowSeconds to cover the configured follow-up window and cue'
        }
        $volumeCommands = 0
        $validTrials = 0
        $result.trials = @(
            for ($trial = 1; $validTrials -lt $Trials; $trial++) {
                if ($ManualTrials) {
                    $null = Read-Host "Next valid trial $($validTrials + 1)/$Trials (window $trial) - press Enter when the speaker is ready"
                    $previous = $latest
                    $events = @((Invoke-RestMethod "$base/voice/log" -TimeoutSec 8).events | Sort-Object seq)
                    if (!$events.Count -or $events[-1].core_epoch -ne $previous.core_epoch -or $events[-1].seq -lt $previous.seq) {
                        throw "Core restarted before trial $trial"
                    }
                    if ($previous.seq -notin $events.seq) { throw "Voice log lost events before trial $trial" }
                    $latest = $events[-1]
                    $betweenTrialEvents = @(Select-WakeEvents $events $previous.seq)
                    $betweenTrial = @($betweenTrialEvents | Where-Object kind -in 'keyword_wake','asr_wake_admitted')
                    $volumeCommands += @($betweenTrialEvents | Where-Object kind -eq 'volume_set').Count
                }
                $baseline = $latest
                $beforeTrial = @(Select-WakeEvents $events 0)
                $observed = [Collections.Generic.List[object]]::new()
                $promptAt = [DateTimeOffset]::UtcNow
                $timer = [Diagnostics.Stopwatch]::StartNew()
                Write-Host ("[{0:HH:mm:ss.fff}] Target trial {1}/{2} (window {3}) - say the wake phrase once now." -f $promptAt.ToLocalTime(), ($validTrials + 1), $Trials, $trial)
                do {
                    Start-Sleep -Milliseconds 500
                    $events = @((Invoke-RestMethod "$base/voice/log" -TimeoutSec 8).events | Sort-Object seq)
                    if (!$events.Count -or $events[-1].core_epoch -ne $baseline.core_epoch) { throw "Core restarted during trial $trial" }
                    if ($latest.seq -notin $events.seq) { throw "Voice log lost events during trial $trial" }
                    foreach ($event in (Select-WakeEvents $events $latest.seq)) { $observed.Add($event) }
                    $latest = $events[-1]
                } while ($timer.Elapsed.TotalSeconds -lt $WindowSeconds)
                $volumeCommands += @($observed | Where-Object kind -eq 'volume_set').Count
                $local = @($observed | Where-Object kind -eq 'keyword_wake')
                $completed = @(Select-CompletedCue ($beforeTrial + $observed.ToArray()) $baseline.seq)
                $trialReport = [ordered]@{
                    trial = $trial
                    prompt_utc = $promptAt.ToString('o')
                    window_ms = $timer.ElapsedMilliseconds
                    after_sequence = $baseline.seq
                    last_sequence = $latest.seq
                    speech_segments = @($observed | Where-Object kind -eq 'mic_segment_closed').Count
                    local_wakes = $local.Count
                    kws_verified = @(Measure-WakeTrial $observed.ToArray())
                    asr_wakes = @($observed | Where-Object kind -eq 'asr_wake_admitted').Count
                    cue_completed = $completed.Count
                    cue_timings = $completed
                    stages = Measure-WakeStages $observed.ToArray()
                    events = $observed.ToArray()
                }
                if ($ManualTrials) {
                    do {
                        $heard = (Read-Host 'Result? y = heard, n = missed, u = unsure, s = skipped or unsynchronized').Trim().ToLowerInvariant()
                    } until ($heard -in 'y','n','u','s')
                    $trialReport['heard'] = switch ($heard) { 'y' { $true }; 'n' { $false }; 'u' { $null } }
                    $trialReport['valid_spoken_trial'] = $heard -in 'y','n'
                    $trialReport['operator_result'] = $heard
                    $trialReport['between_trial_wakes'] = $betweenTrial
                    if ($trialReport['valid_spoken_trial']) { $validTrials++ }
                } else {
                    $validTrials++
                }
                [pscustomobject]$trialReport
            }
        )
        $result.current_sequence = $latest.seq
        $result.gateway_volume_commands = $volumeCommands
        if ($ManualTrials) {
            $result.valid_spoken_trials = $validTrials
            $result.heard_trials = @($result.trials | Where-Object { $_.valid_spoken_trial -and $_.heard }).Count
        }
    } elseif ($PSBoundParameters.ContainsKey('AfterSequence')) {
        if ($latest.core_epoch -ne $CoreEpoch -or $latest.seq -lt $AfterSequence) { throw 'Core restarted after the baseline' }
        if ($AfterSequence -notin $events.seq) { throw 'The baseline is no longer in the voice log' }
        $result.events = @(Select-WakeEvents $events $AfterSequence)
        $result.stages = Measure-WakeStages $result.events
    }
    [pscustomobject]$result | ConvertTo-Json -Depth 16
} finally {
    Invoke-Device forward --remove "tcp:$port"
}
