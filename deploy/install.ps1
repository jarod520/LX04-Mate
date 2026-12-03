[CmdletBinding(DefaultParameterSetName = 'Release')]
param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory, ParameterSetName = 'Release')][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [Parameter(Mandatory, ParameterSetName = 'Release')][string]$Core,
    [Parameter(Mandatory, ParameterSetName = 'Release')][string]$Gateway,
    [Parameter(Mandatory, ParameterSetName = 'Release')][string]$KwsDir,
    [Parameter(ParameterSetName = 'Release')][string]$SileroModel,
    [Parameter(ParameterSetName = 'Release')][string]$WebDist,
    [Parameter(ParameterSetName = 'Release')][string]$PowerKeyWatcher,
    [Parameter(Mandatory, ParameterSetName = 'OtaOnly')][switch]$OtaOnly,
    [Parameter(Mandatory, ParameterSetName = 'OtaOnly')][Parameter(ParameterSetName = 'Release')][string]$OtaBinary,
    [Parameter(Mandatory, ParameterSetName = 'OtaOnly')][Parameter(ParameterSetName = 'Release')][string]$OtaPublicKey,
    [Parameter(ParameterSetName = 'Release')][switch]$ExperimentalPlaybackGain,
    [Parameter(ParameterSetName = 'Release')][ValidateSet(1, 8, 16, 32, 64)][int]$ExperimentalAecGain,
    [Parameter(ParameterSetName = 'Release')][string]$ExperimentalVpmWorker,
    [Parameter(ParameterSetName = 'Release')][switch]$ExperimentalDualKws,
    [Parameter(ParameterSetName = 'Release')][string]$ExperimentalSpatialProfile
)
$ErrorActionPreference = 'Stop'
function Invoke-MateAdb {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw 'ADB command failed' }
}
if (!$OtaOnly) {
    $Core = (Resolve-Path -LiteralPath $Core).Path
    $Gateway = (Resolve-Path -LiteralPath $Gateway).Path
    $KwsDir = (Resolve-Path -LiteralPath $KwsDir).Path
    if ($SileroModel) {
        $SileroModel = (Resolve-Path -LiteralPath $SileroModel).Path
        $expectedHash = '9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6'
        if ((Get-FileHash -LiteralPath $SileroModel -Algorithm SHA256).Hash -ne $expectedHash) {
            throw 'Silero model SHA-256 does not match the supported model'
        }
    }
    if ($WebDist) {
        $WebDist = (Resolve-Path -LiteralPath $WebDist).Path
        if (!(Test-Path -LiteralPath "$WebDist/index.html" -PathType Leaf) -or
            !(Test-Path -LiteralPath "$WebDist/assets" -PathType Container)) {
            throw 'WebDist must contain the built console index.html and assets directory'
        }
        . "$PSScriptRoot/web-assets.ps1"
        Assert-MateWebAssets $WebDist
    }
    if ((Test-Path -LiteralPath "$KwsDir/parallel-first-pass" -PathType Leaf) -and !$ExperimentalSpatialProfile) {
        throw 'Parallel KWS requires ExperimentalSpatialProfile'
    }
    if ($ExperimentalSpatialProfile) {
        if ($ExperimentalDualKws -or !$ExperimentalVpmWorker -or !$ExperimentalAecGain) {
            throw 'ExperimentalSpatialProfile requires ExperimentalVpmWorker and ExperimentalAecGain and cannot be combined with ExperimentalDualKws'
        }
        $ExperimentalSpatialProfile = (Resolve-Path -LiteralPath $ExperimentalSpatialProfile).Path
        $profile = Get-Item -LiteralPath $ExperimentalSpatialProfile
        if ($profile.PSIsContainer -or $profile.Length -ne 2064) {
            throw 'ExperimentalSpatialProfile must be a 2064-byte soft-reference.f32 file'
        }
    }
    if ($ExperimentalDualKws -and !$ExperimentalVpmWorker) {
        throw 'ExperimentalDualKws requires ExperimentalVpmWorker and ExperimentalAecGain'
    }
    if ($ExperimentalVpmWorker) {
        if (!$ExperimentalAecGain) { throw 'ExperimentalVpmWorker requires ExperimentalAecGain' }
        $ExperimentalVpmWorker = (Resolve-Path -LiteralPath $ExperimentalVpmWorker).Path
        if (!(Test-Path -LiteralPath $ExperimentalVpmWorker -PathType Leaf)) { throw 'VPM worker must be a file' }
    }
    if ($PowerKeyWatcher) { $PowerKeyWatcher = (Resolve-Path -LiteralPath $PowerKeyWatcher).Path }
}
if ([bool]$OtaBinary -ne [bool]$OtaPublicKey) { throw 'Supply OtaBinary and OtaPublicKey together' }
if ($OtaBinary) {
    $OtaBinary = (Resolve-Path -LiteralPath $OtaBinary).Path
    $OtaPublicKey = (Resolve-Path -LiteralPath $OtaPublicKey).Path
    $reader = [IO.BinaryReader]::new([IO.File]::OpenRead($OtaBinary))
    try { $header = $reader.ReadBytes(20) } finally { $reader.Dispose() }
    if ($header.Length -ne 20 -or [BitConverter]::ToString($header, 0, 6) -ne '7F-45-4C-46-01-01' -or
        $header[18] -ne 40 -or $header[19] -ne 0) {
        throw 'OtaBinary must be a 32-bit little-endian ARM ELF executable'
    }
    if ((Get-Content -LiteralPath $OtaPublicKey -Raw).Trim() -cnotmatch '^[0-9a-fA-F]{64}$') {
        throw 'OtaPublicKey must contain a 32-byte public key in hex'
    }
}
$root = '/data/adb/lx04-mate'
$stageName = if ($OtaOnly) { 'ota-tools-' + [guid]::NewGuid().ToString('N') } else { $Release }
$stage = "$root/incoming/$stageName"
Invoke-MateAdb shell '[ "$(id -u)" = 0 ] && [ "$(getprop ro.product.model)" = LX04 ]'
$payload = @($OtaBinary, $OtaPublicKey, "$PSScriptRoot/matectl.sh")
if (!$OtaOnly) {
    $payload += @($Core, $Gateway, $KwsDir, $SileroModel, $WebDist, $PowerKeyWatcher, $ExperimentalVpmWorker, $ExperimentalSpatialProfile,
            "$PSScriptRoot/core-options.sh", "$PSScriptRoot/gateway-options.sh", "$PSScriptRoot/boot.sh")
}
$requiredKiB = 0L
foreach ($path in $payload | Where-Object { $_ }) {
    $item = Get-Item -LiteralPath $path
    if ($item.PSIsContainer) {
        $requiredKiB += 4
        foreach ($entry in (Get-ChildItem -LiteralPath $path -Recurse -Force)) {
            $requiredKiB += if ($entry.PSIsContainer) { 4 } else { 4 * [long][Math]::Ceiling($entry.Length / 4096) }
        }
    } else {
        $requiredKiB += 4 * [long][Math]::Ceiling($item.Length / 4096)
    }
}
# Toybox df can include reserved blocks. Use the filesystem's available block count.
$usage = Invoke-MateAdb shell "stat -f -c '%a %S' /data" | Select-Object -Last 1
if ($usage -notmatch '^\s*(\d+)\s+([1-9]\d*)\s*$') { throw 'Could not determine free space on /data' }
$availableBlocks = [long]$Matches[1]
$blockSize = [long]$Matches[2]
$availableKiB = [long][Math]::Floor(($availableBlocks * $blockSize) / 1024)
if ($availableKiB -lt $requiredKiB) {
    throw "Insufficient space on /data for $stageName (available $availableKiB KiB, payload estimate $requiredKiB KiB)"
}
if ($OtaOnly) {
    Invoke-MateAdb shell "umask 077; test -s '$root/active' && mkdir -p '$root/incoming' && mkdir '$stage'"
} else {
    Invoke-MateAdb shell "umask 077; mkdir -p '$root/releases' '$root/incoming' && test ! -e '$root/releases/$Release' && mkdir '$stage'"
}
try {
    if (!$OtaOnly) {
        if ($SileroModel -or $WebDist) {
            Invoke-MateAdb push $Core "$stage/hm-core.bin"
            Invoke-MateAdb push "$PSScriptRoot/core-options.sh" "$stage/hm-core"
            Invoke-MateAdb shell "/system/bin/sh -n '$stage/hm-core' && chmod 700 '$stage/hm-core.bin'"
            if ($SileroModel) {
                Invoke-MateAdb push $SileroModel "$stage/silero_vad.onnx"
                Invoke-MateAdb shell "chmod 600 '$stage/silero_vad.onnx' && '$stage/hm-core.bin' --version | grep -q '(vad silero)'"
            }
            if ($WebDist) {
                Invoke-MateAdb push $WebDist "$stage/web"
                Invoke-MateAdb shell "test -s '$stage/web/index.html' && test -d '$stage/web/assets'"
            }
        } else {
            Invoke-MateAdb push $Core "$stage/hm-core"
        }
        if ($ExperimentalPlaybackGain -or $ExperimentalAecGain) {
            Invoke-MateAdb push $Gateway "$stage/lx04-mate-gateway.bin"
            Invoke-MateAdb push "$PSScriptRoot/gateway-options.sh" "$stage/lx04-mate-gateway"
            if ($ExperimentalPlaybackGain) {
                Invoke-MateAdb shell "touch '$stage/gateway-playback-gain' && chmod 600 '$stage/gateway-playback-gain'"
            }
            if ($ExperimentalAecGain) {
                Invoke-MateAdb shell "printf '%s\n' '$ExperimentalAecGain' > '$stage/gateway-aec-gain' && chmod 600 '$stage/gateway-aec-gain'"
            }
            if ($ExperimentalVpmWorker) {
                Invoke-MateAdb push $ExperimentalVpmWorker "$stage/lx04-vpm-worker"
                Invoke-MateAdb shell "chmod 700 '$stage/lx04-vpm-worker'"
            }
            if ($ExperimentalSpatialProfile) {
                Invoke-MateAdb push $ExperimentalSpatialProfile "$stage/soft-reference.f32"
                Invoke-MateAdb shell "chmod 600 '$stage/soft-reference.f32'"
            }
            if ($ExperimentalDualKws) {
                Invoke-MateAdb shell "touch '$stage/gateway-dual-kws' && chmod 600 '$stage/gateway-dual-kws'"
            }
            Invoke-MateAdb shell "/system/bin/sh -n '$stage/lx04-mate-gateway' && chmod 700 '$stage/lx04-mate-gateway.bin'"
        } else {
            Invoke-MateAdb push $Gateway "$stage/lx04-mate-gateway"
        }
        if ($PowerKeyWatcher) {
            Invoke-MateAdb push $PowerKeyWatcher "$stage/lx04-power-key"
            Invoke-MateAdb shell "chmod 700 '$stage/lx04-power-key' && '$stage/lx04-power-key' --self-test"
        }
        Invoke-MateAdb push $KwsDir "$stage/kws"
        Invoke-MateAdb push "$PSScriptRoot/boot.sh" "$stage/boot.sh"
    }
    Invoke-MateAdb push "$PSScriptRoot/matectl.sh" "$stage/matectl"
    if ($OtaBinary) {
        Invoke-MateAdb push $OtaBinary "$stage/lx04-ota"
        Invoke-MateAdb push $OtaPublicKey "$stage/ota.pub"
    }
    $install = @'
set -eu
umask 077
root=@ROOT@
stage=@STAGE@
ota_only=@OTA_ONLY@
/system/bin/sh -n "$stage/matectl"
if [ -f "$stage/boot.sh" ]; then /system/bin/sh -n "$stage/boot.sh"; fi
install_manager() {
    if [ -e "$root/matectl" ]; then
        if cmp -s "$stage/matectl" "$root/matectl"; then return 0; fi
        [ ! -e "$root/ota.pending" ] || { echo 'OTA recovery required' >&2; exit 1; }
        installed=$(sha256sum "$root/matectl")
        case "${installed%% *}" in
            3e794796b49a0c1b9cfe1bf1220fa68a92a8436acddd7ec381feb56165357eeb|551491eadda71703936ae3339e31fdf9819ace60ae3544bdfb25416853a20ab7|5e7a1e5bf14e73856c8de43acb5813b6a9f1fd176c4d235788c51f55f301fc77|f25abf5b737c773b042f236257058d73944e62842c239ee108caad2098c62e3b|40c431fd8966bd371441ee6742b5179827a18395581bd81fbb544285b6aeece3|75a2b733adc7666f8bb9095308c594e5cc8cb0fc3548e104860819cbc53545f3|27e2e2909c346bc7166f1ecf9415891451110126d453f9a546d4fdebe34177fa|484ba9cd6763b54981e95e743d0be6eef6d565fd18bb023d221588a5489ed511) ;;
            *) echo 'Installed matectl differs from the supported legacy manager' >&2; exit 1 ;;
        esac
    fi
    chmod 700 "$stage/matectl"
    mv "$stage/matectl" "$root/matectl"
}
check_ota_key() {
    [ -f "$stage/ota.pub" ] || return 0
    [ ! -e "$root/ota.pending" ] || { echo 'OTA recovery required' >&2; exit 1; }
    if [ -e "$root/ota.pub" ]; then
        existing_key=$(cat "$root/ota.pub")
        staged_key=$(cat "$stage/ota.pub")
        [ "$existing_key" = "$staged_key" ] || { echo 'Installed OTA public key differs' >&2; exit 1; }
    fi
}
provision_ota() {
    [ -f "$stage/ota.pub" ] || return 0
    if [ -e "$root/ota.pub" ]; then
        rm "$stage/ota.pub"
    else
        chmod 600 "$stage/ota.pub"
        mv "$stage/ota.pub" "$root/ota.pub"
    fi
    chmod 700 "$stage/lx04-ota"
    mv "$stage/lx04-ota" "$root/lx04-ota"
}
install_tools() {
    flock -x 9
    check_ota_key
    install_manager
    provision_ota
}
publish() {
flock -x 7
if [ "$ota_only" = true ]; then
    test -s "$root/active"
    install_tools 9>"$root/manage.lock"
    return
fi
if [ -e "$root/boot.sh" ]; then
    cmp -s "$stage/boot.sh" "$root/boot.sh" || { echo 'Installed boot.sh differs' >&2; exit 1; }
else
    chmod 700 "$stage/boot.sh"
    mv "$stage/boot.sh" "$root/boot.sh"
fi
install_tools 9>"$root/manage.lock"
rm -f "$stage/matectl" "$stage/boot.sh"
"$root/matectl" publish @RELEASE@
}
publish 7>"$root/install.lock"
'@
    $install = $install.Replace("`r`n", "`n")
    Invoke-MateAdb shell $install.Replace('@ROOT@', $root).Replace('@STAGE@', $stage).Replace('@RELEASE@', $Release).Replace('@OTA_ONLY@', ([string][bool]$OtaOnly).ToLowerInvariant())
} finally {
    Invoke-MateAdb shell "rm -rf -- '$stage'"
}
