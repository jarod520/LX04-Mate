[CmdletBinding(DefaultParameterSetName = 'Capture')]
param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory, ParameterSetName = 'Capture')][string]$OutputDirectory,
    [Parameter(ParameterSetName = 'Capture')][switch]$IncludeOemProcessed,
    [Parameter(ParameterSetName = 'Capture')][ValidateLength(1, 64)][string]$MarkedWakeWord,
    [Parameter(Mandatory, ParameterSetName = 'Check')][switch]$CheckOemProcessed
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw "ADB failed with exit code $LASTEXITCODE" }
}
function Get-OemProcessedPosition {
    $query = @"
set -eu
pid=`$(pidof MiVpmService)
for fd in /proc/`$pid/fd/*; do
    path=`$(readlink "`$fd") || continue
    case "`$path" in
        /storage/emulated/0/vpm/wav/VpmService_processed_*.wav)
            printf '%s %s %s ' "`$pid" "`${fd##*/}" "`$path"
            stat -c '%i %s' "`$path"
            ;;
    esac
done
"@
    $line = @(Invoke-Device shell ($query -replace "`r", ''))
    $pattern = '^(\d+) (\d+) (/storage/emulated/0/vpm/wav/VpmService_processed_\d+\.wav) (\d+) (\d+)$'
    if ($line.Count -ne 1 -or $line[0] -cnotmatch $pattern) {
        throw 'Expected one active OEM processed output. Check the developer device debug state.'
    }
    [pscustomobject]@{
        Pid = $Matches[1]; Descriptor = $Matches[2]; Path = $Matches[3]
        Inode = $Matches[4]; Bytes = [long]$Matches[5]
    }
}
if ($CheckOemProcessed) {
    $position = Get-OemProcessedPosition
    [pscustomobject]@{
        Device = $Device
        Active = $true
        BytesBeforeRotation = 10485804 - $position.Bytes
        CanFitCapture = $position.Bytes -ge 44 -and ($position.Bytes - 44) % 2 -eq 0 -and
            $position.Bytes + 800000 -lt 10485804
    }
    return
}
if ($MarkedWakeWord -and $IncludeOemProcessed) {
    throw 'The 120-second marked run exceeds the OEM rotation window checked by this script'
}
$recordMode = if ($MarkedWakeWord) { 'input-record-wake' } else { 'input-record' }
$seconds = if ($MarkedWakeWord) { 120 } else { 20 }
$expectedFrames = $seconds * 16000
$wakeWord = if ($MarkedWakeWord) { $MarkedWakeWord } else { '你好高达' }
$markers = [System.Collections.Generic.List[object]]::new()
$complete = $false
$probe = (Resolve-Path -LiteralPath "$PSScriptRoot/../../build/audio-probe/audio-probe").Path
$split = "$PSScriptRoot/split-lx04-mics.mjs"
$null = Get-Command node -ErrorAction Stop
$output = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
$raw = Join-Path $output 'capture.pcm'
$remote = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-mic-field.XXXXXX').Trim()
if ($remote -cnotmatch '^/data/local/tmp/lx04-mic-field\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    Invoke-Device push $probe "$remote/audio-probe"
    if ($IncludeOemProcessed) {
        $before = Get-OemProcessedPosition
        if ($before.Bytes -lt 44 -or ($before.Bytes - 44) % 2 -or $before.Bytes + 800000 -ge 10485804) {
            throw 'OEM file has insufficient capture space before rotation. Retry after the next rotation.'
        }
    }
    Invoke-Device shell "chmod 700 '$remote/audio-probe' && umask 077 && '$remote/audio-probe' $recordMode '$remote/capture.pcm'" |
        ForEach-Object {
            "$(Get-Date -Format o) $_" | Add-Content -LiteralPath (Join-Path $output 'capture.log') -Encoding utf8
            if ($_ -match '^SAY_WAKE attempt=(\d+) frame=(\d+) seconds=(\d+)$') {
                $markers.Add([pscustomobject]@{attempt=[int]$Matches[1]; frame=[int]$Matches[2]; seconds=[int]$Matches[3]})
                Write-Host "第 $($Matches[1]) 次，现在说「$wakeWord」"
            } else {
                Write-Host $_
                if ($MarkedWakeWord -and $_ -match "^io mode=input-record-wake frames=$expectedFrames target=$expectedFrames .* xruns=0 ") {
                    $complete = $true
                }
            }
        }
    if ($IncludeOemProcessed) {
        $after = Get-OemProcessedPosition
        $delta = $after.Bytes - $before.Bytes
        if ($before.Pid -ne $after.Pid -or $before.Descriptor -ne $after.Descriptor -or
            $before.Path -ne $after.Path -or $before.Inode -ne $after.Inode -or
            $delta -lt 608000 -or $delta -gt 800000 -or $delta % 2) {
            throw 'OEM capture changed files or its sample count was out of range.'
        }
        $skip = $before.Bytes / 2
        $count = $delta / 2
        $source = "/proc/$($after.Pid)/fd/$($after.Descriptor)"
        Invoke-Device shell "umask 077; dd if='$source' of='$remote/oem.pcm' bs=2 skip=$skip count=$count 2>/dev/null"
        $confirmed = Get-OemProcessedPosition
        if ($after.Pid -ne $confirmed.Pid -or $after.Descriptor -ne $confirmed.Descriptor -or
            $after.Path -ne $confirmed.Path -or $after.Inode -ne $confirmed.Inode -or $after.Bytes -gt $confirmed.Bytes) {
            throw 'OEM output rotated during extraction.'
        }
        $oem = Join-Path $output 'oem.pcm'
        Invoke-Device pull "$remote/oem.pcm" $oem
        if ((Get-Item -LiteralPath $oem).Length -ne $delta) { throw 'Incomplete OEM PCM window' }
        [pscustomobject]@{ start = $before; end = $after; sample_rate = 16000; channels = 1 } |
            ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $output 'oem-window.json') -Encoding utf8
    }
    Invoke-Device pull "$remote/capture.pcm" $raw
    if ((Get-Item -LiteralPath $raw).Length -ne ($expectedFrames * 6)) { throw 'Incomplete LX04 recording' }
    if ($MarkedWakeWord) {
        if (!$complete -or $markers.Count -ne 10) { throw 'Capture did not report complete XRUN-free audio and ten prompts' }
        for ($i = 0; $i -lt 10; $i++) {
            $promptSeconds = 20 + $i * 8
            if ($markers[$i].attempt -ne ($i + 1) -or $markers[$i].seconds -ne $promptSeconds -or $markers[$i].frame -ne ($promptSeconds * 16000)) {
                throw 'The capture prompt positions differ from the planned schedule'
            }
        }
        [pscustomobject]@{ sample_rate=16000; frames=$expectedFrames; keyword=$wakeWord; prompts=$markers.ToArray() } |
            ConvertTo-Json -Depth 3 | Set-Content -LiteralPath (Join-Path $output 'wake-prompts.json') -Encoding utf8
    }
    & node $split $raw (Join-Path $output 'tracks')
    if ($LASTEXITCODE -ne 0) { throw 'Splitting LX04 microphone tracks failed' }
} finally {
    Invoke-Device shell "rm -f '$remote/audio-probe' '$remote/capture.pcm' '$remote/oem.pcm' && rmdir '$remote'"
}
