param([ValidateSet('status','start','stop','install','restore-r21e')] [string]$Action='status', [Parameter(Mandatory)][string]$Serial, [string]$Adb='adb')
$ErrorActionPreference='Stop'
$root='/data/adb/lx04-mate'
$k="$root/releases/field-followup-a10d6446/kws"
function Invoke-LivingMate([string]$line) {
    $ans=& $adb -s $serial shell $line
    if($LASTEXITCODE){throw '设备执行失败'}
    $ans
}
function Get-LivingHash([string]$path) {
    ((Invoke-LivingMate "sha256sum $path") -split ' ')[0]
}
if((Invoke-LivingMate 'getprop ro.product.model') -ne 'LX04' -or (Invoke-LivingMate "cat $root/active") -ne 'field-followup-a10d6446'){throw '设备或基础版本不匹配'}
$h21e='99bf671ca7e9dd92e11047d7cf53d1d7b16f5d88d88762feb4f347b10d830b8d'
$h23b='68a75cc8496de4765b558373c50c15db285bdac5f9957234924c0e800ac37105'
function Start-LivingMate([string]$gate) {
    Invoke-LivingMate "$root/matectl start"
    for($i=0;$i -lt 28;$i++){
        Start-Sleep 2
        if((Invoke-LivingMate "pidof $gate && grep 'kws active after' $root/gateway.log |tail -1;exit 0") -match 'kws active after'){
            if($gate -eq 'gate-r23b'){
                Invoke-LivingMate "grep -F '[wake13] active' $root/gateway.log"
                $line=Invoke-LivingMate "grep 'ready in .*threshold=' $root/gateway.log |tail -1"
                if($line -notmatch 'threshold=0\.020 '){throw "Unexpected KWS configuration $line"}
            }
            return
        }
    }
    throw '未就绪'
}
function Set-LivingMate([string]$sh,[string]$gate){
    Invoke-LivingMate "cd $k && cp -p mate-r1/$sh run.next && $root/matectl stop && mv run.next run.sh"
    Start-LivingMate $gate
}
if($Action -in 'install','restore-r21e'){
    if((Get-LivingHash "$k/run.sh") -notin $h21e,$h23b){throw '当前已有另一版本，请勿覆盖'}
    if((Get-LivingHash "$k/mate-r1/r21e.sh") -ne $h21e -or (Get-LivingHash "$k/mate-r1/gate-r21e") -ne 'c0195ad24c53906bd8bbed48a0bcd94e2472062fadbd8500185f4363d5beb1d1'){throw 'R21e 恢复文件无效'}
    if((Get-LivingHash "$k/mate-r1/kw.txt") -ne '965491fc452f284fa4ec2dc097679395a7d8435a30079225abc9032ac7e48965'){throw '词表有改动'}
    if($Action -eq 'install'){
        foreach($f in 'gate-r23b','r23b.sh'){
            $h=if($f -eq 'gate-r23b'){'fb33b50767215a1a70d85457c865dc21899d6b37f4094f1c1d8462e19cc17882'}else{$h23b}
            if((Get-FileHash "$PSScriptRoot/$f").Hash -ne $h){throw '本地文件校验失败'}
            & $adb -s $serial push "$PSScriptRoot/$f" "$k/mate-r1/$f.new"
            if($LASTEXITCODE -or (Get-LivingHash "$k/mate-r1/$f.new") -ne $h){throw '上传校验失败'}
            Invoke-LivingMate "cd $k/mate-r1 && chmod 700 $f.new && mv $f.new $f"
        }
        try {Set-LivingMate 'r23b.sh' 'gate-r23b'} catch {Set-LivingMate 'r21e.sh' 'gate-r21e';throw}
    } else {Set-LivingMate 'r21e.sh' 'gate-r21e'}
}
if($Action -eq 'stop'){Invoke-LivingMate "$root/matectl stop"}
if($Action -eq 'start'){Invoke-LivingMate "$root/matectl start"}
Invoke-LivingMate "$root/matectl status; ps -A |grep -E 'gate-r|hm-kws.real';grep 'kws active after' $root/gateway.log|tail -1"
