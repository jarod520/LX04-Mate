param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][string]$GatewayPath,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$CoreRelease,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [ValidateRange(5, 120)][int]$Seconds = 45
)
$ErrorActionPreference = 'Stop'
function Invoke-Lx04Adb {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw 'LX04 ADB command failed' }
}

$ctl = '/data/adb/lx04-mate/matectl'
if ((Invoke-Lx04Adb shell "$ctl status") -notcontains 'stopped') {
    throw 'Stop the deployed Home Mate instance before capturing the OEM response'
}
$gateway = (Resolve-Path -LiteralPath $GatewayPath).Path
if (Test-Path -LiteralPath $OutputDirectory) { throw 'Choose a new output directory' }
$output = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$temp = (Invoke-Lx04Adb shell 'mktemp -d /data/local/tmp/lx04-oem.XXXXXX').Trim()
if ($temp -cnotmatch '^/data/local/tmp/lx04-oem\.[A-Za-z0-9]+$') {
    throw 'Unexpected device temporary directory'
}
try {
    Invoke-Lx04Adb push $gateway "$temp/gateway"
    $remote = (Get-Content -Raw -LiteralPath "$PSScriptRoot/capture-oem.sh").Replace("`r`n", "`n")
    Invoke-Lx04Adb shell ("temp=$temp`ncore=/data/adb/lx04-mate/releases/$CoreRelease/hm-core`nseconds=$Seconds`n" + $remote) |
        Tee-Object -FilePath (Join-Path $output 'capture.log')
    Invoke-Lx04Adb pull "$temp/audio.log" (Join-Path $output 'audio.log')
    $reference = Join-Path $output 'ref.pcm'
    Invoke-Lx04Adb pull "$temp/state/aec-measure/ref.pcm" $reference
    $expected = [math]::Ceiling($Seconds * 16000 / 1280) * 1280 * 2
    if ((Get-Item -LiteralPath $reference).Length -ne $expected) { throw 'Incomplete hardware reference track' }
} finally {
    Invoke-Lx04Adb shell "rm -rf -- '$temp'; test ! -e '$temp'"
}
