param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [Parameter(Mandatory)][ValidateSet('Low','Standard','High')][string]$Preset,
    [Parameter(Mandatory)][ValidateSet('Front','Side','Far','Quiet','TV','XiaoAi','Fan','TVAndFan')][string]$Condition,
    [ValidateRange(1,20)][int]$Trials = 5,
    [ValidateRange(5,120)][int]$WindowSeconds = 8,
    [ValidateSet('Quiet','TV','XiaoAi','Fan','TVAndFan')][string]$Background = 'Quiet',
    [ValidateRange(0.1,20.0)][double]$DistanceMeters
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE) { throw "ADB failed with exit code $LASTEXITCODE" }
}
function Get-Baseline {
    $status = Invoke-Device shell '/data/adb/lx04-mate/matectl status; pidof xiaonexus-resident xiaonexus-agent xiaonexus-supervisor xiaonexus-frida || :'
    $media = Invoke-Device shell dumpsys audio | Select-String '^\s*- STREAM_MUSIC:' -Context 0, 6 | Select-Object -First 1
    $current = $media.Context.PostContext | Where-Object { $_ -match '^\s*Current:' } | Select-Object -First 1
    if ($current -notmatch '2 \(speaker\): (\d+)') { throw 'Cannot read speaker media volume' }
    [pscustomobject]@{ status = $status; speaker_volume = [int]$Matches[1] }
}
$threshold, $score = switch ($Preset) {
    Low { 0.10; 3.8 }
    Standard { 0.07; 4.0 }
    High { 0.05; 4.2 }
}
$positive = $Condition -in 'Front','Side','Far'
if (!$positive -and ($PSBoundParameters.ContainsKey('DistanceMeters') -or $PSBoundParameters.ContainsKey('Background'))) {
    throw 'Use DistanceMeters and Background with Front, Side or Far. For controls, select the background as Condition.'
}
if (!$positive) { $Background = $Condition }
if (!$positive -and !$PSBoundParameters.ContainsKey('Trials')) { $Trials = 1 }
$baseline = Get-Baseline
if ($baseline.status -notcontains 'stopped') { throw 'Stop the installed Mate before field testing' }
$directory = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-kws-field.XXXXXX').Trim()
if ($directory -cnotmatch '^/data/local/tmp/lx04-kws-field\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    $port = (Invoke-Device forward tcp:0 tcp:32489).Trim()
    if ($port -notmatch '^\d+$') { throw 'Cannot establish ADB forwarding' }
    $base = "http://127.0.0.1:$port/api/v0"
    $seconds = 135 + $Trials * ($WindowSeconds + 4)
    $setup = @"
set -eu
umask 077
trap 'kill `${core:-} `${gateway:-} 2>/dev/null || :; wait || :' EXIT
bundle=/data/adb/lx04-mate/releases/$Release
dir=$directory
test -s "`$bundle/silero_vad.onnx"
mkdir "`$dir/kws"
for file in hm-kws run.sh libonnxruntime.so libsherpa-onnx-c-api.so model; do
    ln -s "`$bundle/kws/`$file" "`$dir/kws/`$file"
done
cp "`$bundle/kws/kw.txt" "`$dir/kws/kw.txt"
HM_DISCOVERY_DISABLE=1 HM_DATA_DIR="`$dir/data" HM_BIND=127.0.0.1:32489 HM_GATEWAY_BIND=127.0.0.1:32491 "`$bundle/hm-core" >"`$dir/core.log" 2>&1 &
core=`$!
"`$bundle/lx04-mate-gateway" 32491 "`$dir/state" "`$dir/kws" >"`$dir/gateway.log" 2>&1 &
gateway=`$!
for i in `$(seq 1 $seconds); do
    [ ! -e "`$dir/done" ] || exit 0
    kill -0 "`$core" "`$gateway" || exit 1
    sleep 1
done
"@
    $job = Start-Job -ArgumentList $AdbPath,$Device,$setup -ScriptBlock {
        param($adb,$device,$setup)
        & $adb -s $device shell $setup
        if ($LASTEXITCODE) { throw 'Isolated Core or gateway exited' }
    }
    function Wait-Speaker([switch]$Applied) {
        for ($attempt = 0; $attempt -lt 35 -and $job.State -in 'Running','NotStarted'; $attempt++) {
            try {
                $speaker = (Invoke-RestMethod "$base/mode" -TimeoutSec 3).devices | Where-Object device -eq 'lx04-mate'
                if ($speaker.kws.state -eq 'running' -and $speaker.mic.vad.endpoint.kind -eq 'silero' -and
                    $speaker.mic.vad.endpoint.stats.frames -gt 0 -and (!$Applied -or
                    ([Math]::Abs($speaker.kws.threshold - $threshold) -lt 0.001 -and [Math]::Abs($speaker.kws.score - $score) -lt 0.001))) { return }
            } catch { }
            Start-Sleep -Milliseconds 750
        }
        throw 'KWS and Silero did not become ready with the requested settings'
    }
    Wait-Speaker
    $json = @{ kws_threshold = $threshold; kws_score = $score; wake_ack = @{ enabled = $false } } | ConvertTo-Json -Compress
    Invoke-RestMethod "$base/mode/lx04-mate" -Method Put -ContentType 'application/json' -Body $json -TimeoutSec 10 | Out-Null
    Invoke-RestMethod "$base/reflex/deploy" -Method Post -ContentType 'application/json' -Body '{"device":"lx04-mate"}' -TimeoutSec 70 | Out-Null
    Wait-Speaker -Applied
    [pscustomobject]@{ release=$Release; preset=$Preset; condition=$Condition; threshold=$threshold; score=$score;
        background=$Background; distance_m=if ($PSBoundParameters.ContainsKey('DistanceMeters')) { $DistanceMeters };
        speaker_volume=$baseline.speaker_volume; trials=$Trials; window_seconds=$WindowSeconds } | ConvertTo-Json -Compress
    $kinds = 'keyword_source','keyword_wake','keyword_stop','asr_wake_admitted',
        'mic_segment_closed','mic_transcript_source','mic_ignored_unwoken','kws_suspect_wake_dropped'
    $results = [Collections.Generic.List[object]]::new()
    for ($trial = 1; $trial -le $Trials; $trial++) {
        $seen = [Collections.Generic.HashSet[long]]::new()
        $before = @((Invoke-RestMethod "$base/voice/log" -TimeoutSec 3).events | Sort-Object seq)
        foreach ($event in $before) { $null = $seen.Add([long]$event.seq) }
        $lastEvent = $before | Select-Object -Last 1
        if ($positive) { Write-Output "READY $trial/$Trials $Condition. Say the wake phrase once now (background: $Background)." }
        else { Write-Output "READY $trial/$Trials $Condition. Start the control condition now." }
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $events = [Collections.Generic.List[object]]::new()
        do {
            Start-Sleep -Milliseconds 500
            if ($job.State -ne 'Running') { throw 'Isolated Mate exited during a field window' }
            $recent = @((Invoke-RestMethod "$base/voice/log" -TimeoutSec 3).events | Sort-Object seq)
            if ($lastEvent -and (!$recent.Count -or $recent[-1].core_epoch -ne $lastEvent.core_epoch)) {
                throw "Core restarted during trial $trial"
            }
            if ($recent.Count -ge 100 -and (!$lastEvent -or $lastEvent.seq -notin $recent.seq)) {
                throw "Voice log rolled over during trial $trial"
            }
            foreach ($event in $recent) {
                if ($seen.Add([long]$event.seq) -and $event.device -eq 'lx04-mate' -and $event.kind -in $kinds) {
                    $events.Add(($event | Select-Object seq,ts_ms,kind,provenance,rms_dbfs,kws_tier,wake_dur_ms,max_gap_ms,l2_passed,self_heard,duration_ms,close_reason,input_id,outcome,reason,pre_wake_speech_ms,open_speech_elapsed_ms,lag_ms))
                }
            }
            if ($recent.Count) { $lastEvent = $recent[-1] }
        } while ($timer.Elapsed.TotalSeconds -lt $WindowSeconds)
        $localWakes = @($events | Where-Object kind -eq 'keyword_wake').Count
        $result = [pscustomobject]@{ trial=$trial; window_ms=$timer.ElapsedMilliseconds;
            local_wakes=$localWakes;
            keyword_stops=@($events | Where-Object kind -eq 'keyword_stop').Count;
            l2_failed_candidates=@($events | Where-Object { $_.kind -eq 'keyword_source' -and $_.l2_passed -eq $false }).Count;
            asr_wakes=@($events | Where-Object kind -eq 'asr_wake_admitted').Count;
            speech_segments=@($events | Where-Object kind -eq 'mic_segment_closed').Count;
            ignored_unwoken=@($events | Where-Object kind -eq 'mic_ignored_unwoken').Count;
            mid_segment_wake_drops=@($events | Where-Object {
                $_.kind -eq 'kws_suspect_wake_dropped' -and $_.reason -eq 'mid_segment_wake_trigger'
            }).Count;
            events=$events.ToArray() }
        $results.Add($result)
        $result | ConvertTo-Json -Depth 5 -Compress
    }
    $wakeWindows = @($results | Where-Object local_wakes -gt 0).Count
    [pscustomobject]@{
        condition=$Condition; background=$Background; preset=$Preset; prompted=$positive;
        windows=$results.Count; observed_ms=($results | Measure-Object window_ms -Sum).Sum;
        windows_with_local_wake=$wakeWindows;
        missed_prompt_windows=if ($positive) { $results.Count - $wakeWindows };
        false_wake_windows=if (!$positive) { $wakeWindows };
        keyword_stops=($results | Measure-Object keyword_stops -Sum).Sum;
        local_wakes=($results | Measure-Object local_wakes -Sum).Sum;
        l2_failed_candidates=($results | Measure-Object l2_failed_candidates -Sum).Sum;
        asr_wakes=($results | Measure-Object asr_wakes -Sum).Sum;
        speech_segments=($results | Measure-Object speech_segments -Sum).Sum;
        mid_segment_wake_drops=($results | Measure-Object mid_segment_wake_drops -Sum).Sum;
        missed_prompt_windows_with_speech=if ($positive) {
            @($results | Where-Object { $_.local_wakes -eq 0 -and $_.speech_segments -gt 0 }).Count
        }
    } | ConvertTo-Json -Compress
    $audioRows = @(Invoke-Device shell "grep -E '^LX04 AAudio (input (interrupted )?frames=|output samples=)' '$directory/gateway.log' || :")
    [pscustomobject]@{ audio_counters = $audioRows } | ConvertTo-Json -Compress
} finally {
    try {
        if ($job) {
            Invoke-Device shell "touch '$directory/done'"
            if (!(Wait-Job $job -Timeout 8)) { throw 'Timed out waiting for isolated Mate to exit' }
        }
        Invoke-Device shell "test ! -L '$directory' && test `$(readlink -f '$directory') = '$directory' && rm -r -- '$directory'"
        if ($job) { Receive-Job $job -AutoRemoveJob -Wait }
    } finally {
        if ($port -match '^\d+$') { Invoke-Device forward --remove "tcp:$port" }
    }
    $after = Get-Baseline
    if (($baseline.status -join "`n") -cne ($after.status -join "`n") -or $baseline.speaker_volume -ne $after.speaker_volume) {
        throw 'Installed Mate status, XiaoNexus PIDs or speaker volume changed during the test'
    }
    Write-Output 'Installed Mate status, XiaoNexus PIDs and speaker volume matched.'
}
