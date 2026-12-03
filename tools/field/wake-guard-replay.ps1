param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [string]$RecordedCase,
    [string]$CorePath
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE) { throw "ADB failed with exit code $LASTEXITCODE" }
}
function Get-InstalledState {
    Invoke-Device shell '/data/adb/lx04-mate/matectl status; for name in MiVpmService xiaonexus-resident xiaonexus-agent xiaonexus-supervisor xiaonexus-frida; do echo "$name=$(pidof "$name" | tr " " "\n" | sort -n | tr "\n" " ")"; done'
}
$baseline = Get-InstalledState
if ($baseline -notcontains 'stopped') { throw 'Use a development LX04 with its installed Mate stopped' }
$socketTable = Invoke-Device shell 'cat /proc/net/tcp /proc/net/tcp6'
# 32689 and 32691 in the kernel socket table. State 0A is LISTEN.
if ($socketTable -match '^\s*\d+:\s+[0-9A-F]+:(7FB1|7FB3)\s+[0-9A-F]+:[0-9A-F]+\s+0A\s') {
    throw 'An LX04 replay port is already listening. Identify that process before starting another replay.'
}
$node = (Get-Command node -CommandType Application).Source
$directory = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-wake-replay.XXXXXX').Trim()
if ($directory -cnotmatch '^/data/local/tmp/lx04-wake-replay\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    $httpPort = (Invoke-Device forward tcp:0 tcp:32689).Trim()
    $gatewayPort = (Invoke-Device forward tcp:0 tcp:32691).Trim()
    if ($httpPort -notmatch '^\d+$' -or $gatewayPort -notmatch '^\d+$') { throw 'Cannot establish ADB forwarding' }
    # Select Silero explicitly because the release launcher enables it for all inputs.
    $silero = 'off'
    if ($RecordedCase) {
        $RecordedCase = (Resolve-Path -LiteralPath $RecordedCase).Path
        $silero = "/data/adb/lx04-mate/releases/$Release/silero_vad.onnx"
        Invoke-Device shell "test -s '$silero'"
    }
    $coreBinary = "/data/adb/lx04-mate/releases/$Release/hm-core.bin"
    if ($CorePath) {
        $coreBinary = "$directory/hm-core.bin"
        Invoke-Device push (Resolve-Path -LiteralPath $CorePath).Path $coreBinary | Out-Host
        Invoke-Device shell "chmod 700 '$coreBinary'"
    }
    $setup = @"
set -eu
umask 077
cd '$directory'
export HM_DISCOVERY_DISABLE=1 HM_SILERO_VAD='$silero' HM_DATA_DIR='$directory/data'
export HM_BIND=127.0.0.1:32689 HM_GATEWAY_BIND=127.0.0.1:32691
'$coreBinary' >core.log 2>&1 &
core=`$!
trap 'kill "`$core" 2>/dev/null || :; wait || :' EXIT
for i in `$(seq 1 60); do
    [ ! -f done ] || exit 0
    kill -0 "`$core" || exit 1
    sleep 1
done
"@
    $job = Start-Job -ArgumentList $AdbPath,$Device,$setup -ScriptBlock {
        param($adb,$device,$setup)
        & $adb -s $device shell $setup
        if ($LASTEXITCODE) { throw 'Isolated Core exited unexpectedly' }
    }
    $replayArgs = @("$PSScriptRoot/wake-guard-replay.mjs", $httpPort, $gatewayPort)
    if ($RecordedCase) { $replayArgs += $RecordedCase }
    & $node @replayArgs
    if ($LASTEXITCODE) { throw 'Wake guard replay failed' }
} finally {
    try {
        if ($job) {
            Invoke-Device shell "touch '$directory/done'"
            if (!(Wait-Job $job -Timeout 62)) { throw 'Timed out waiting for isolated Core to exit' }
        }
        Invoke-Device shell "test ! -L '$directory' && test `$(readlink -f '$directory') = '$directory' && rm -r -- '$directory'"
        if ($job) { Receive-Job $job -AutoRemoveJob -Wait }
    } finally {
        if ($httpPort -match '^\d+$') { Invoke-Device forward --remove "tcp:$httpPort" }
        if ($gatewayPort -match '^\d+$') { Invoke-Device forward --remove "tcp:$gatewayPort" }
    }
    $stateChanges = @(Compare-Object $baseline (Get-InstalledState))
    if ($stateChanges.Count) {
        $details = ($stateChanges | ForEach-Object { "$($_.SideIndicator) $($_.InputObject)" }) -join ', '
        throw "Installed service state changed ($details)"
    }
}
