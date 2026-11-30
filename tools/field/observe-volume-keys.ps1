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
    if ($line -cmatch '^H: Handlers=.*\b(event[0-9]+)\b' -and $inputName -cin @('mtk-kpd', 'mtk-pmic-keys')) {
        $keyDevices[$inputName] = "/dev/input/$($Matches[1])"
    }
}
if ($keyDevices.Count -ne 2) { throw 'LX04 keypad or PMIC keys were not found' }
$before = Read-SpeakerVolume
$command = @'
set -o pipefail
observe() {
    (timeout -k 1 @SECONDS@ getevent -ltq "$2" || case $? in 124|142) true ;; *) false ;; esac) |
        sed -n "/EV_KEY.*KEY_VOLUME\(UP\|DOWN\)/s/^/$1 /p"
}
observe mtk-kpd @KEYPAD@ &
keypad=$!
observe mtk-pmic-keys @PMIC@ &
pmic=$!
wait "$keypad"
keypad_status=$?
wait "$pmic"
pmic_status=$?
[ "$keypad_status" -eq 0 ] && [ "$pmic_status" -eq 0 ]
'@
$command = $command.Replace('@SECONDS@', [string]$Seconds).Replace('@KEYPAD@', $keyDevices['mtk-kpd']).Replace('@PMIC@', $keyDevices['mtk-pmic-keys'])
Write-Output "READY volume-key capture window: $Seconds seconds"
Invoke-Lx04Adb shell $command
[pscustomobject]@{ speaker_volume_before = $before; speaker_volume_after = (Read-SpeakerVolume) } | ConvertTo-Json -Compress
