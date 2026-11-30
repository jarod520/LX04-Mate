function Assert-MateWebAssets {
    param([string]$WebDirectory)
    $index = [IO.File]::ReadAllText((Join-Path $WebDirectory 'index.html'))
    $assetReferences = [regex]::Matches($index, '(?i)\b(?:src|href)\s*=\s*["''](?<path>/assets/[A-Za-z0-9._/-]+)["'']')
    $hasScript = $false
    foreach ($reference in $assetReferences) {
        $relative = $reference.Groups['path'].Value.TrimStart('/')
        if ($relative.Split('/') -match '^(?:\.|\.\.|)$') { throw "Invalid Web asset reference $relative" }
        $asset = Get-Item -Force -LiteralPath (Join-Path $WebDirectory $relative) -ErrorAction SilentlyContinue
        if (!$asset -or $asset.PSIsContainer -or $asset.Length -eq 0) { throw "Missing or empty Web asset $relative" }
        if ($relative.EndsWith('.js', [StringComparison]::OrdinalIgnoreCase)) { $hasScript = $true }
    }
    if (!$hasScript) { throw 'Web index must reference its built JavaScript entry in /assets' }
}
