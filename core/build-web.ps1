$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath "$PSScriptRoot/..").Path
$source = "$repo/upstream/home-mate"
$buildRoot = "$repo/build/web"
$stage = "$buildRoot/$([guid]::NewGuid().ToString('n'))"
New-Item -ItemType Directory -Force $stage | Out-Null
try {
    $archive = "$stage/web.tar"
    git -C $source archive --format=tar --output=$archive HEAD web
    if ($LASTEXITCODE) { throw 'Could not stage pinned Web sources' }
    tar -xf $archive -C $stage
    if ($LASTEXITCODE) { throw 'Could not extract Web sources' }
    git -C $stage init --quiet
    if ($LASTEXITCODE) { throw 'Could not initialize Web build directory' }
    git -C $stage apply "$PSScriptRoot/lx04-web-vad.patch"
    if ($LASTEXITCODE) { throw 'LX04 Web patch does not apply' }
    git -C $stage apply "$PSScriptRoot/lx04-web-kws.patch"
    if ($LASTEXITCODE) { throw 'LX04 Web KWS patch does not apply' }
    Push-Location "$stage/web"
    try {
        npm ci
        if ($LASTEXITCODE) { throw 'Could not install locked Web dependencies' }
        npm run build
        if ($LASTEXITCODE) { throw 'Web build failed' }
    } finally {
        Pop-Location
    }
    $dist = "$buildRoot/dist-$([IO.Path]::GetFileName($stage))"
    Move-Item -LiteralPath "$stage/web/dist" -Destination $dist
    Write-Output $dist
} finally {
    $path = (Resolve-Path -LiteralPath $stage).Path
    if ([IO.Path]::GetDirectoryName($path) -ne (Resolve-Path -LiteralPath $buildRoot).Path) {
        throw 'Unexpected Web staging directory'
    }
    Remove-Item -LiteralPath $path -Recurse -Force
}
