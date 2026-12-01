param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [long]$AfterSequence,
    [long]$CoreEpoch
)
$ErrorActionPreference = 'Stop'
if ($PSBoundParameters.ContainsKey('AfterSequence') -ne $PSBoundParameters.ContainsKey('CoreEpoch')) {
    throw 'Pass both AfterSequence and CoreEpoch from the same initial snapshot'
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
    if ($PSBoundParameters.ContainsKey('AfterSequence')) {
        if ($latest.core_epoch -ne $CoreEpoch -or $latest.seq -lt $AfterSequence) { throw 'Core restarted after the baseline' }
        if ($AfterSequence -notin $events.seq) { throw 'The baseline is no longer in the voice log' }
        $kinds = 'mic_speech_started','mic_segment_closed','mic_transcript_source','mic_ignored_unwoken','keyword_source',
            'keyword_wake','keyword_ignored','asr_wake_admitted','kws_bare_wake_confirmed',
            'kws_suspect_wake_dropped','wake_ack','wake_ack_settled','play_finished'
        $result.events = @($events | Where-Object {
            $_.seq -gt $AfterSequence -and $_.device -eq 'lx04-mate' -and $_.kind -in $kinds
        } | Select-Object seq,ts_ms,kind,reason,outcome,close_reason,duration_ms,played_ms,rms_dbfs,
            keyword,provenance,fed_ms,lag_ms,kws_tier,wake_dur_ms,max_gap_ms,l2_passed,self_heard,play_id,
            pre_wake_speech_ms,open_speech_elapsed_ms)
    }
    [pscustomobject]$result | ConvertTo-Json -Depth 8
} finally {
    Invoke-Device forward --remove "tcp:$port"
}
