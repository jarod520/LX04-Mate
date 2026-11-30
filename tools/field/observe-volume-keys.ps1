param(
    [Parameter(Mandatory)][string]$Device,
    [string]$AdbPath = 'adb',
    [ValidateRange(2, 60)][int]$Seconds = 20
)
$ErrorActionPreference = 'Stop'
function Invoke-Lx04Adb {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw 'LX04 ADB command failed' }
}
function Read-SpeakerVolume {
    $stream = Invoke-Lx04Adb shell dumpsys audio | Select-String '^\s*- STREAM_MUSIC:' -Context 0, 6 | Select-Object -First 1
    $current = $stream.Context.PostContext | Where-Object { $_ -match '^\s*Current:' } | Select-Object -First 1
    if ($current -match '2 \(speaker\): (\d+)') { return [int]($Matches[1]) }
    throw 'Cannot read Android media volume on speaker'
}
if ((Invoke-Lx04Adb shell getprop ro.product.model).Trim() -ne 'LX04') { throw 'Select an LX04 ADB device' }
$keyDevices = @{}
$inputName = ''
foreach ($line in (Invoke-Lx04Adb shell cat /proc/bus/input/devices)) {
    if ($line -cmatch '^N: Name="([^"]+)"$') { $inputName = $Matches[1] }
    if ($line -cmatch '^H: Handlers=.*\b(event[0-9]+)\b' -and $inputName -cin @('mtk-kpd', 'mtk-pmic-keys', 'fts_ts')) {
        $keyDevices[$inputName] = "/dev/input/$($Matches[1])"
    }
}
if ($keyDevices.Count -ne 3) { throw 'LX04 keypad, PMIC keys or FTS node was not found' }
$before = Read-SpeakerVolume
$keys = @{ '0072' = 'KEY_VOLUMEDOWN'; '0073' = 'KEY_VOLUMEUP'; '0074' = 'KEY_POWER' }
$actions = @{ '00000000' = 'UP'; '00000001' = 'DOWN'; '00000002' = 'REPEAT' }
$jobs = @()
try {
    foreach ($name in $keyDevices.Keys) {
        $jobs += Start-Job -ArgumentList $AdbPath, $Device, $Seconds, $name, $keyDevices[$name] -ScriptBlock {
            param($adb, $serial, $duration, $name, $node)
            & $adb -s $serial shell -tt "timeout -k 1 $duration getevent -t -q $node" | ForEach-Object {
                if ($_ -match '^\s*\[\s*\d+\.\d+\]') { "$name $_" }
            }
            if ($LASTEXITCODE -notin @(0, 124, 142)) { throw "getevent failed for $name with exit code $LASTEXITCODE" }
        }
    }
    Write-Output "READY key capture window: $Seconds seconds"
    $jobs | Receive-Job -Wait | ForEach-Object {
        if ($_ -match '^(mtk-kpd|mtk-pmic-keys|fts_ts)\s+(\[\s*\d+\.\d+\])\s+0001\s+(007[234])\s+(0000000[012])\s*$') {
            '{0} {1} {2} {3}' -f $Matches[1], $Matches[2], $keys[$Matches[3]], $actions[$Matches[4]]
        }
    }
} finally {
    if ($jobs.Count) { $jobs | Remove-Job -Force }
}
[pscustomobject]@{ speaker_volume_before = $before; speaker_volume_after = (Read-SpeakerVolume) } | ConvertTo-Json -Compress
