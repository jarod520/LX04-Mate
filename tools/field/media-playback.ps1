param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][ValidatePattern('^\d{1,3}(\.\d{1,3}){3}:\d+$')][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^\d{1,3}(\.\d{1,3}){3}$')][string]$HostAddress,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [string]$GatewayBinary,
    [switch]$Uninterrupted
)
$ErrorActionPreference = 'Stop'
$node = (Get-Command node -CommandType Application).Source
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE) { throw "ADB failed with exit code $LASTEXITCODE" }
}
function Get-InstalledState {
    $status = Invoke-Device shell '/data/adb/lx04-mate/matectl status; pidof xiaonexus-resident xiaonexus-agent xiaonexus-supervisor xiaonexus-frida || :'
    $media = Invoke-Device shell dumpsys audio | Select-String '^\s*- STREAM_MUSIC:' -Context 0,6 | Select-Object -First 1
    $current = $media.Context.PostContext | Where-Object { $_ -match '^\s*Current:' } | Select-Object -First 1
    if ($current -notmatch '2 \(speaker\): (\d+)') { throw 'Cannot read speaker media volume' }
    return $status + @("speaker_volume=$($Matches[1])")
}
$before = Get-InstalledState
if ($before -notcontains 'stopped') { throw 'Use a development LX04 with its installed Mate stopped' }
$dir = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-media.XXXXXX').Trim()
if ($dir -cnotmatch '^/data/local/tmp/lx04-media\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    $port = (Invoke-Device forward tcp:0 tcp:32789).Trim()
    if ($port -notmatch '^\d+$') { throw 'Cannot establish ADB forwarding' }
    $gatewayLaunch = '"$bundle/lx04-mate-gateway" 32791 "$PWD/state" "$bundle/kws"'
    if ($GatewayBinary) {
        $candidate = (Resolve-Path -LiteralPath $GatewayBinary).Path
        Invoke-Device push $candidate "$dir/gateway.bin" | Out-Null
        Invoke-Device shell "chmod 700 '$dir/gateway.bin'"
        $gatewayLaunch = @"
set --
if [ -f "`$bundle/gateway-playback-gain" ]; then set -- --experimental-playback-gain; fi
if [ -f "`$bundle/gateway-aec-gain" ]; then
    read -r LX04_AEC_GAIN < "`$bundle/gateway-aec-gain"
    export LX04_AEC_GAIN
    set -- "`$@" --aec
fi
./gateway.bin 32791 "`$PWD/state" "`$bundle/kws" "`$@"
"@
    }
    $setup = @"
set -eu
umask 077
cd '$dir'
mkdir data
for file in home-mate.db home-mate.db-wal secret.key; do
    if [ -f "/data/adb/lx04-mate/data/`$file" ]; then cp "/data/adb/lx04-mate/data/`$file" data/; fi
done
bundle=/data/adb/lx04-mate/releases/$Release
HM_DISCOVERY_DISABLE=1 HM_DATA_DIR='$dir/data' HM_BIND=127.0.0.1:32789 HM_GATEWAY_BIND=127.0.0.1:32791 "`$bundle/hm-core" >core.log 2>&1 &
core=`$!
trap 'kill `${core:-} `${gateway:-} 2>/dev/null || :; wait || :' EXIT
$gatewayLaunch >gateway.log 2>&1 &
gateway=`$!
for i in `$(seq 1 110); do
    [ ! -e done ] || exit 0
    kill -0 "`$core" "`$gateway" || exit 1
    sleep 1
done
"@
    $job = Start-Job -ArgumentList $AdbPath,$Device,$setup -ScriptBlock {
        param($adb,$serial,$setup)
        & $adb -s $serial shell $setup
        if ($LASTEXITCODE) { throw 'Isolated runtime exited unexpectedly' }
    }
    $ready = $false
    for ($i = 0; $i -lt 35 -and $job.State -in 'Running','NotStarted'; $i++) {
        try { $ready = (Invoke-RestMethod "http://127.0.0.1:$port/api/v0/config/services" -TimeoutSec 2).llm.configured } catch { }
        if ($ready) { break }
        Start-Sleep -Milliseconds 500
    }
    if (!$ready) { throw 'Isolated Core with LLM configuration did not start' }
    & $node "$PSScriptRoot/media-playback.mjs" $port $HostAddress ($Device -split ':')[0] ([int]$Uninterrupted.IsPresent)
    $rc = $LASTEXITCODE
    Invoke-Device shell "grep -E '^LX04 AAudio output' '$dir/gateway.log' || :"
    if ($rc) { throw "Media test failed with exit code $rc" }
} finally {
    try {
        if ($job) {
            Invoke-Device shell "touch '$dir/done'"
            if (!(Wait-Job $job -Timeout 15)) { throw 'Timed out waiting for isolated runtime to exit' }
        }
        Invoke-Device shell "test ! -L '$dir' && test `$(readlink -f '$dir') = '$dir' && rm -r -- '$dir'"
        if ($job) { Receive-Job $job -AutoRemoveJob -Wait }
    } finally {
        if ($port -match '^\d+$') { Invoke-Device forward --remove "tcp:$port" }
        $after = Get-InstalledState
        if (($before -join "`n") -cne ($after -join "`n")) { throw 'Installed Mate status, XiaoNexus PIDs or speaker volume changed' }
        $after
    }
}
