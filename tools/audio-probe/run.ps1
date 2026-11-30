param(
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidateSet('input','input3','output','duplex','duplex3','alignment','aec','near','coexist','cue')][string]$Mode,
    [string]$AdbPath = 'adb'
)
$ErrorActionPreference = 'Stop'
$binary = (Resolve-Path -LiteralPath "$PSScriptRoot/../../build/audio-probe/audio-probe").Path
$model = & $AdbPath -s $Device shell getprop ro.product.model
if ($LASTEXITCODE -ne 0 -or "$model".Trim() -ne 'LX04') { throw 'Selected ADB device is not an LX04' }
$mktemp = & $AdbPath -s $Device shell 'mktemp -d /data/local/tmp/hm-lx04-audio.XXXXXX'
$probe = "$mktemp".Trim()
if ($LASTEXITCODE -ne 0 -or $probe -cnotmatch '^/data/local/tmp/hm-lx04-audio\.[a-zA-Z0-9]+$') { throw 'Unexpected device probe directory' }
try {
    & $AdbPath -s $Device push $binary "$probe/audio-probe"
    if ($LASTEXITCODE -ne 0) { throw 'Probe upload failed' }
    & $AdbPath -s $Device push "$PSScriptRoot/watch.sh" "$probe/watch.sh"
    if ($LASTEXITCODE -ne 0) { throw 'Test script upload failed' }
    & $AdbPath -s $Device shell "sh '$probe/watch.sh' '$probe' '$Mode'"
    $probeExit = $LASTEXITCODE
    Write-Output "Probe exit: $probeExit"
} finally {
    & $AdbPath -s $Device shell "rm -rf -- '$probe'; test ! -e '$probe'"
    if ($LASTEXITCODE -ne 0) { throw 'Probe directory cleanup could not be verified' }
}
exit $probeExit
