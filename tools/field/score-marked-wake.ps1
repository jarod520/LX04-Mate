param(
    [Parameter(Mandatory)][string]$PromptsPath,
    [Parameter(Mandatory)][string]$EventsPath
)
$ErrorActionPreference = 'Stop'
$manifest = Get-Content -LiteralPath $PromptsPath -Raw | ConvertFrom-Json
$prompts = @($manifest.prompts)
if ($manifest.sample_rate -ne 16000 -or $manifest.frames -ne 1920000 -or $prompts.Count -ne 10 -or !$manifest.keyword) {
    throw 'Expected the 120-second marked wake capture manifest'
}
for ($i = 0; $i -lt $prompts.Count; $i++) {
    if ($prompts[$i].attempt -ne ($i + 1) -or $prompts[$i].frame -ne ((20 + $i * 8) * 16000)) {
        throw 'The indexed prompt frames do not match the 10-attempt schedule'
    }
}
$events = @(Get-Content -LiteralPath $EventsPath | ConvertFrom-Json)
$ready = @($events | Where-Object event -eq 'ready')
$end = @($events | Where-Object event -eq 'exit')
$candidates = @($events | Where-Object event -eq 'keyword')
if ($ready.Count -ne 1 -or $end.Count -ne 1 -or $end[0].fed_samples -ne $manifest.frames -or
    $end[0].detections -ne $candidates.Count -or ($candidates | Where-Object { $_.fed_samples -le 0 -or $_.fed_samples -gt $manifest.frames })) {
    throw 'KWS event log does not account for the complete marked recording'
}
$accepted = @($candidates | Where-Object { $_.tier -eq 'real' -and $_.l2_passed -eq $true })
# Use the reported audio cursor. The two seconds between response windows leave room to identify unprompted events.
$windowFrames = 6 * $manifest.sample_rate
$matched = [Collections.Generic.HashSet[int]]::new()
$unprompted = [Collections.Generic.List[object]]::new()
$duplicates = [Collections.Generic.List[object]]::new()
$other = [Collections.Generic.List[object]]::new()
foreach ($hit in $accepted) {
    if ($hit.keyword -cne $manifest.keyword) {
        $other.Add($hit)
        continue
    }
    $prompt = $prompts | Where-Object { $hit.fed_samples -ge $_.frame -and $hit.fed_samples -lt ($_.frame + $windowFrames) }
    if (!$prompt) {
        $unprompted.Add($hit)
    } elseif (!$matched.Add($prompt.attempt)) {
        $duplicates.Add($hit)
    }
}
[pscustomobject]@{
    keyword = $manifest.keyword
    frames = $manifest.frames
    candidates = $candidates.Count
    matched_attempts = @($prompts | Where-Object { $matched.Contains($_.attempt) } | Select-Object -ExpandProperty attempt)
    missed_attempts = @($prompts | Where-Object { !$matched.Contains($_.attempt) } | Select-Object -ExpandProperty attempt)
    unprompted_ms = @($unprompted | Select-Object -ExpandProperty fed_ms)
    duplicate_ms = @($duplicates | Select-Object -ExpandProperty fed_ms)
    other_keywords = @($other | Select-Object keyword, fed_ms)
} | ConvertTo-Json -Depth 4
