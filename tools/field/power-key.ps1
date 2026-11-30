param(
    [Parameter(Mandatory)][string]$Device,
    [string]$AdbPath = 'adb',
    [ValidateRange(5, 180)][int]$Seconds = 90
)
$ErrorActionPreference = 'Stop'
$AdbPath = (Get-Command $AdbPath -CommandType Application).Source
function Invoke-Lx04Adb {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE) { throw 'LX04 ADB command failed' }
}
$root = '/data/adb/lx04-mate'
$ctl = "$root/matectl"
$initial = Invoke-Lx04Adb shell "$ctl status"
$selected = $initial | Where-Object { $_ -match '^release=[a-zA-Z0-9][a-zA-Z0-9._-]*$' } | Select-Object -First 1
if (!$selected -or $initial -notcontains 'stopped') { throw 'Select the test release and stop Mate first' }
$release = $selected.Substring(8)
$watcher = "$root/releases/$release/lx04-power-key"
Invoke-Lx04Adb shell "test -x '$watcher'"
$pidsCommand = 'pidof xiaonexus-resident xiaonexus-agent xiaonexus-supervisor xiaonexus-frida'
$pids = Invoke-Lx04Adb shell $pidsCommand
$tmp = (Invoke-Lx04Adb shell 'mktemp -d /data/local/tmp/lx04-key-test.XXXXXX').Trim()
if ($tmp -cnotmatch '^/data/local/tmp/lx04-key-test\.[a-zA-Z0-9]{6}$') { throw 'Unexpected device directory' }
$port = $null
$job = $null
$ready = $false
$running = $false
$completed = $false
$gestures = 0
try {
    $port = (Invoke-Lx04Adb forward tcp:0 tcp:31889).Trim()
    if ($port -notmatch '^\d+$') { throw 'ADB forwarding failed' }
    $command = @"
set -eu
'$watcher' 2>&1 &
watcher_pid=`$!
trap 'kill "`$watcher_pid" 2>/dev/null || :; wait "`$watcher_pid" 2>/dev/null || :' EXIT
for i in `$(seq 1 $Seconds); do
    if [ -f '$tmp/done' ]; then exit 0; fi
    kill -0 "`$watcher_pid"
    sleep 1
done
"@
    $job = Start-Job -ArgumentList $AdbPath,$Device,$command -ScriptBlock {
        param($adb,$serial,$command)
        & $adb -s $serial shell $command
        if ($LASTEXITCODE) { throw 'Power key watcher exited unexpectedly' }
    }
    do {
        foreach ($line in (Receive-Job $job)) {
            Write-Output $line
            if ($line -eq 'power-key ready (toggle)') {
                $ready = $true
                Write-Output 'READY: double-press the middle key to start Mate.'
            }
            if ($line -eq 'power-key double press') { $gestures++ }
            if ($line -eq 'Mate toggle failed') { throw $line }
        }
        if ($ready) {
            $status = Invoke-Lx04Adb shell "$ctl status"
            if ($running -and $gestures -eq 2 -and $status -contains 'stopped') {
                $completed = $true
                Write-Output 'PASS: second double press stopped Mate.'
                break
            }
            if (!$running -and $gestures -eq 1 -and ($status -match '^running=\d+$')) {
                $speaker = $null
                try {
                    $mode = Invoke-RestMethod "http://127.0.0.1:$port/api/v0/mode" -TimeoutSec 2
                    $speaker = $mode.devices | Where-Object device -eq 'lx04-mate'
                } catch {}
                if ($speaker.kws.state -eq 'running' -and $speaker.mic.vad.endpoint.kind -eq 'silero' -and $speaker.mic.vad.endpoint.stats.frames -gt 0) {
                    $running = $true
                    Write-Output "READY: Mate running, KWS ready, Silero frames=$($speaker.mic.vad.endpoint.stats.frames). Double-press again to stop."
                }
            }
        }
        Start-Sleep -Milliseconds 500
    } while ($job.State -in @('NotStarted','Running'))
    Receive-Job $job
    if (!$completed) { throw 'Window ended without a verified start and stop' }
} finally {
    try {
        if ($job) {
            Invoke-Lx04Adb shell "if [ -d '$tmp' ]; then touch '$tmp/done'; fi"
            if (!(Wait-Job $job -Timeout 5)) { throw 'Watcher cleanup did not finish' }
        }
    } finally {
        if ($job) { Remove-Job $job -Force }
        try {
            Invoke-Lx04Adb shell "$ctl stop && $ctl status"
            if ("$(Invoke-Lx04Adb shell $pidsCommand)" -ne "$pids") { throw 'XiaoNexus PID set changed' }
        } finally {
            if ($port -match '^\d+$') { Invoke-Lx04Adb forward --remove "tcp:$port" }
            Invoke-Lx04Adb shell "if [ -d '$tmp' ]; then rm -f '$tmp/done' && rmdir '$tmp'; fi"
        }
    }
}
