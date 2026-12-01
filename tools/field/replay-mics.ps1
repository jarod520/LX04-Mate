param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [Parameter(Mandatory)][string]$TracksDirectory,
    [ValidateRange(0,20)][double]$BackgroundSeconds = 0,
    [switch]$AlignedOem
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw "ADB failed with exit code $LASTEXITCODE" }
}
$names = if ($AlignedOem) { 'mic', 'oem' } else { 'mic0', 'mic1', 'mean' }
$tracks = foreach ($name in $names) {
    Get-Item -LiteralPath (Join-Path $TracksDirectory "$name.pcm")
}
$length = $tracks[0].Length
if (!$length -or ($length % 2) -or ($tracks | Where-Object { $_.Length -ne $length })) {
    throw 'Expected equal-length, nonempty 16 kHz S16LE mono tracks'
}
$alignment = $null
$alignmentPath = Join-Path $TracksDirectory 'alignment.json'
if ($AlignedOem -and (Test-Path -LiteralPath $alignmentPath -PathType Leaf)) {
    $alignment = Get-Content -LiteralPath $alignmentPath -Raw | ConvertFrom-Json
    if ($alignment.sample_rate -ne 16000 -or $alignment.samples -ne $length / 2) {
        throw 'Alignment metadata does not match the PCM samples'
    }
    foreach ($name in $names) {
        $span = $alignment.tracks.$name
        if (($span.source_start_sample -isnot [long] -and $span.source_start_sample -isnot [int]) -or
            $span.source_start_sample -lt 0 -or
            $span.source_end_sample_exclusive -ne $span.source_start_sample + $alignment.samples) {
            throw "Invalid alignment span for $name"
        }
    }
}
if ($BackgroundSeconds * 32000 -gt $length) { throw 'Background marker is past end of tracks' }
$runner = "/data/adb/lx04-mate/releases/$Release/kws/run.sh"
Invoke-Device shell "test -x '$runner'"
$remote = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-mic-replay.XXXXXX').Trim()
if ($remote -cnotmatch '^/data/local/tmp/lx04-mic-replay\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    $report = for ($i = 0; $i -lt $names.Count; $i++) {
        $name = $names[$i]
        $null = Invoke-Device push $tracks[$i].FullName "$remote/$name.pcm"
        $events = @(Invoke-Device shell "'$runner' < '$remote/$name.pcm' 2> '$remote/replay.log' || { cat '$remote/replay.log' >&2; exit 1; }" |
            ForEach-Object { ConvertFrom-Json -InputObject $_ })
        $ready = @($events | Where-Object event -eq 'ready')
        $exit = @($events | Where-Object event -eq 'exit')
        $candidates = @($events | Where-Object event -eq 'keyword')
        $hits = @($candidates | Where-Object { $_.tier -eq 'real' -and $_.l2_passed -eq $true })
        if ($ready.Count -ne 1 -or $exit.Count -ne 1 -or $exit[0].fed_samples -ne $length / 2 -or
            $exit[0].detections -ne $candidates.Count) { throw "Incomplete KWS result for $name" }
        $eventFields = @('keyword', 'fed_ms', 'last_token_s', 'tier', 'l2_passed', 'l2_ms', 'wake_dur_ms', 'max_gap_ms')
        if ($alignment) {
            $micOffset = $alignment.tracks.mic.source_start_sample / 16
            $sourceOffset = $alignment.tracks.$name.source_start_sample / 16
            $eventFields += @(
                @{ Name = 'mic_timeline_ms'; Expression = { $micOffset + $_.fed_ms } },
                @{ Name = 'source_timeline_ms'; Expression = { $sourceOffset + $_.fed_ms } }
            )
        }
        [pscustomobject]@{
            track = $name
            fed_samples = $exit[0].fed_samples
            hits = @($hits | Select-Object -Property $eventFields)
            other_candidates = @($candidates | Where-Object { $_.tier -ne 'real' -or $_.l2_passed -ne $true } |
                Select-Object -Property $eventFields)
            background_hits = @($hits | Where-Object { $_.fed_ms -le $BackgroundSeconds * 1000 }).Count
        }
    }
    [pscustomobject]@{ release = $Release; background_seconds = $BackgroundSeconds; tracks = @($report) } |
        ConvertTo-Json -Depth 5
} finally {
    $remoteTracks = ($names | ForEach-Object { "'$remote/$_.pcm'" }) -join ' '
    Invoke-Device shell "rm -f $remoteTracks '$remote/replay.log' && rmdir '$remote'"
}
