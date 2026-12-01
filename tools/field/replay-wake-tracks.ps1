param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [Parameter(Mandatory)][string]$RawTracks,
    [Parameter(Mandatory)][string]$AecTracks
)
$ErrorActionPreference = 'Stop'
function Invoke-Device {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw "ADB failed with exit code $LASTEXITCODE" }
}
$tracks = foreach ($stage in 'raw','aec') {
    $directory = if ($stage -eq 'raw') { $RawTracks } else { $AecTracks }
    foreach ($name in 'mic0','mic1','mean') {
        $file = Get-Item -LiteralPath (Join-Path $directory "$name.pcm")
        if ($file.PSIsContainer -or !$file.Length -or $file.Length % 2) {
            throw "Expected nonempty 16-bit PCM for $stage/$name"
        }
        [pscustomobject]@{ stage = $stage; name = $name; file = $file }
    }
}
if (@($tracks | ForEach-Object { $_.file.Length } | Sort-Object -Unique).Count -ne 1) {
    throw 'All six tracks must come from the same capture and have equal lengths'
}
$runner = "/data/adb/lx04-mate/releases/$Release/kws/run.sh"
Invoke-Device shell "test -r '$runner'"
$remote = (Invoke-Device shell 'mktemp -d /data/local/tmp/lx04-kws-replay.XXXXXX').Trim()
if ($remote -cnotmatch '^/data/local/tmp/lx04-kws-replay\.[A-Za-z0-9]{6}$') { throw 'Invalid temporary path' }
try {
    $results = foreach ($track in $tracks) {
        Invoke-Device push $track.file.FullName "$remote/input.pcm" | Out-Host
        $events = @(Invoke-Device shell "sh '$runner' < '$remote/input.pcm'" |
            Where-Object { $_ -match '^\{' } | ForEach-Object { $_ | ConvertFrom-Json })
        $ready = @($events | Where-Object event -eq 'ready')
        $exit = @($events | Where-Object event -eq 'exit')
        if ($ready.Count -ne 1 -or $exit.Count -ne 1 -or $exit[0].fed_samples -ne $track.file.Length / 2) {
            throw "Incomplete KWS replay for $($track.stage)/$($track.name)"
        }
        [pscustomobject]@{ stage = $track.stage; track = $track.name; events = $events }
    }
    [pscustomobject]@{ device = $Device; release = $Release; tracks = @($results) } | ConvertTo-Json -Depth 12
} finally {
    Invoke-Device shell "rm -f '$remote/input.pcm' && rmdir '$remote'"
}
