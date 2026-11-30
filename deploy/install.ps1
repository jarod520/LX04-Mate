param(
    [Parameter(Mandatory)][string]$AdbPath,
    [Parameter(Mandatory)][string]$Device,
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._-]*$')][string]$Release,
    [Parameter(Mandatory)][string]$Core,
    [Parameter(Mandatory)][string]$Gateway,
    [Parameter(Mandatory)][string]$KwsDir
)
$ErrorActionPreference = 'Stop'
function Invoke-MateAdb {
    & $AdbPath -s $Device @args
    if ($LASTEXITCODE -ne 0) { throw 'ADB command failed' }
}
$Core = (Resolve-Path -LiteralPath $Core).Path
$Gateway = (Resolve-Path -LiteralPath $Gateway).Path
$KwsDir = (Resolve-Path -LiteralPath $KwsDir).Path
$root = '/data/adb/lx04-mate'
$stage = "$root/incoming/$Release"
Invoke-MateAdb shell '[ "$(id -u)" = 0 ] && [ "$(getprop ro.product.model)" = LX04 ]'
Invoke-MateAdb shell "umask 077; mkdir -p '$root/releases' '$root/incoming' && test ! -e '$root/releases/$Release' && mkdir '$stage'"
try {
    Invoke-MateAdb push $Core "$stage/hm-core"
    Invoke-MateAdb push $Gateway "$stage/lx04-mate-gateway"
    Invoke-MateAdb push $KwsDir "$stage/kws"
    Invoke-MateAdb push "$PSScriptRoot/matectl.sh" "$stage/matectl"
    Invoke-MateAdb push "$PSScriptRoot/boot.sh" "$stage/boot.sh"
    $install = @'
set -eu
umask 077
root=@ROOT@
stage=@STAGE@
/system/bin/sh -n "$stage/matectl"
/system/bin/sh -n "$stage/boot.sh"
publish() {
flock -x 7
for file in matectl boot.sh; do
    if [ -e "$root/$file" ]; then cmp -s "$stage/$file" "$root/$file" || { echo "Installed $file differs" >&2; exit 1; }
    else chmod 700 "$stage/$file"; mv "$stage/$file" "$root/$file"; fi
done
rm -f "$stage/matectl" "$stage/boot.sh"
"$root/matectl" publish @RELEASE@
}
publish 7>"$root/install.lock"
'@
    Invoke-MateAdb shell $install.Replace('@ROOT@', $root).Replace('@STAGE@', $stage).Replace('@RELEASE@', $Release)
} finally {
    Invoke-MateAdb shell "rm -rf -- '$stage'"
}
