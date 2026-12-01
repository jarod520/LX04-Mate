#Requires -Version 7.4
param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [ValidateRange(2, 60)][int]$Seconds = 20
)
$ErrorActionPreference = 'Stop'
$frameBytes = @{ record = 6; processed = 2 }

function Get-ActivePair {
    $query = 'set -eu; pid=$(pidof MiVpmService); for fd in /proc/$pid/fd/*; do path=$(readlink "$fd") || continue; case "$path" in /storage/emulated/0/vpm/wav/VpmService_record_*.wav|/storage/emulated/0/vpm/wav/VpmService_processed_*.wav) printf "%s %s %s " "$pid" "${fd##*/}" "${path##*/}"; stat -Lc "%i %s" "$fd";; esac; done'
    $rows = @(& $AdbPath -s $Device shell $query)
    if ($LASTEXITCODE) { throw 'Cannot read MiVpmService recording descriptors' }
    $pair = @{}
    foreach ($row in $rows) {
        if ($row -cnotmatch '^(\d+) (\d+) (VpmService_(record|processed)_(\d+)\.wav) (\d+) (\d+)$') {
            throw 'Unexpected MiVpmService recording descriptor'
        }
        $kind = $Matches[4]
        if ($pair.ContainsKey($kind)) { throw "Multiple active VPM $kind files" }
        $pair[$kind] = [pscustomobject]@{ source = "/proc/$($Matches[1])/fd/$($Matches[2])";
            file = $Matches[3]; index = $Matches[5]; inode = $Matches[6]; bytes = [long]$Matches[7] }
    }
    if ($pair.Count -ne 2 -or $pair.record.index -ne $pair.processed.index) {
        throw 'Expected a matching pair of active VPM recordings'
    }
    $pair
}

$before = Get-ActivePair
$frames = $Seconds * 16000
$end = [long]::MaxValue
foreach ($kind in $frameBytes.Keys) {
    $track = $before[$kind]
    $stride = $frameBytes[$kind]
    $payload = $track.bytes - 44
    if ($payload -lt 0) { throw "Invalid VPM $kind track length" }
    $header = ((& $AdbPath -s $Device shell "od -An -tx1 -N44 '$($track.source)'") -join ' ') -replace '\s',''
    $pcmFormat = if ($kind -eq 'record') { '01000300803e00000077010006001000' } else { '01000100803e0000007d000002001000' }
    if ($LASTEXITCODE -or $header -cnotmatch "^52494646[0-9a-f]{8}57415645666d742010000000${pcmFormat}64617461[0-9a-f]{8}$") {
        throw "Unexpected VPM $kind WAV format"
    }
    $end = [Math]::Min($end, [long][Math]::Floor($payload / $stride))
}
$start = $end - $frames
if ($start -lt 0) { throw 'The active pair has not accumulated enough audio yet' }
$output = (New-Item -ItemType Directory -Path $OutputDirectory).FullName
foreach ($kind in $frameBytes.Keys) {
    $stride = $frameBytes[$kind]
    $offset = 45 + $start * $stride
    $bytes = $frames * $stride
    $path = Join-Path $output "$kind.pcm"
    $source = $before[$kind].source
    & $AdbPath -s $Device exec-out "tail -c +$offset '$source' | head -c $bytes" > $path
    if ($LASTEXITCODE -or (Get-Item -LiteralPath $path).Length -ne $bytes) { throw "Incomplete VPM $kind track" }
}
$after = Get-ActivePair
foreach ($kind in $frameBytes.Keys) {
    foreach ($field in 'source','file','inode') {
        if ($before[$kind].$field -cne $after[$kind].$field) { throw 'VPM files rotated during extraction' }
    }
    if ($after[$kind].bytes -lt $before[$kind].bytes) { throw 'VPM file shrank during extraction' }
}
[pscustomobject]@{ sample_rate = 16000; frames = $frames; start_frame = $start; sources = $before } |
    ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $output 'vpm-pair.json') -Encoding utf8
Write-Output $output
