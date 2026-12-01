param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE) { throw "ADB failed with exit code $LASTEXITCODE" }
}
function Get-InstalledState {
    Invoke-Device shell '/data/adb/lx04-mate/matectl status; pidof xiaonexus-resident xiaonexus-agent xiaonexus-supervisor xiaonexus-frida || :'
}
$baseline = Get-InstalledState
if ($baseline -notcontains 'stopped') { throw 'Use a development LX04 with its installed Mate stopped' }
$node = (Get-Command node -CommandType Application).Source
$directory = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-wake-replay.XXXXXX').Trim()
if ($directory -cnotmatch '^/data/local/tmp/lx04-wake-replay\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    $httpPort = (Invoke-Device forward tcp:0 tcp:32689).Trim()
    $gatewayPort = (Invoke-Device forward tcp:0 tcp:32691).Trim()
    if ($httpPort -notmatch '^\d+$' -or $gatewayPort -notmatch '^\d+$') { throw 'Cannot establish ADB forwarding' }
    # Run the binary directly so the release launcher cannot force on Silero for this synthetic input.
    $setup = @"
set -eu
umask 077
cd '$directory'
export HM_DISCOVERY_DISABLE=1 HM_SILERO_VAD=off HM_DATA_DIR='$directory/data'
export HM_BIND=127.0.0.1:32689 HM_GATEWAY_BIND=127.0.0.1:32691
/data/adb/lx04-mate/releases/$Release/hm-core.bin >core.log 2>&1 &
core=`$!
trap 'kill "`$core" 2>/dev/null || :; wait || :' EXIT
for i in `$(seq 1 30); do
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
    & $node "$PSScriptRoot/wake-guard-replay.mjs" $httpPort $gatewayPort
    if ($LASTEXITCODE) { throw 'Wake guard replay failed' }
} finally {
    try {
        if ($job) {
            Invoke-Device shell "touch '$directory/done'"
            if (!(Wait-Job $job -Timeout 32)) { throw 'Timed out waiting for isolated Core to exit' }
        }
        Invoke-Device shell "test ! -L '$directory' && test `$(readlink -f '$directory') = '$directory' && rm -r -- '$directory'"
        if ($job) { Receive-Job $job -AutoRemoveJob -Wait }
    } finally {
        if ($httpPort -match '^\d+$') { Invoke-Device forward --remove "tcp:$httpPort" }
        if ($gatewayPort -match '^\d+$') { Invoke-Device forward --remove "tcp:$gatewayPort" }
    }
    if (Compare-Object $baseline (Get-InstalledState)) { throw 'Installed Mate status or XiaoNexus PIDs changed' }
}
