#!/system/bin/sh
# Only for the known exit25 launcher. Run from the existing Mate root.
set -eu
umask 077
root=$PWD
ctl="$root/matectl"
op=$1
release=$2
digest=$3
case "$op" in apply|upgrade|rollback) ;; *) exit 2 ;; esac
case "$release" in ''|.*|*[!A-Za-z0-9._-]*) exit 2 ;; esac
case "$digest" in *[!0-9a-f]*) exit 2 ;; esac
[ "${#digest}" = 64 ]
[ "$(cat active)" = "$release" ]
[ ! -e ota.pending ] && [ ! -e xiaoai-pinned ] || exit 3
cd "$root/releases/$release"
[ -f field-data/.seeded ] && [ -x kws/mate-r1/gate-r25 ]
original=440399d07d1868230c62a2e8d6633f8d5f47ac142cf79418efe6ea4a37de6ac7
old=96c96f1b9c4890849c8b41aa6c9ae42456e6e26e352efed3304d9557c278672c
backup=hm-core.before-screen26
file=screen26-$digest.gz
tmp=hm-core.screen26-stage
sha(){ hash=$(sha256sum "$1"); printf '%s' "${hash%% *}"; }
[ ! -e "$tmp" ]
[ -s "exit25-$old.gz" ] && [ -f viewer26.sh ]
if [ "$op" != rollback ]; then
    if [ "$op" = upgrade ]; then
        # Only known on-device pilots. Keep the original exit25 rollback.
        case "$(sha hm-core)" in
          59dbf2203ac7c51ab197b7edbea71e4791630775a19871f3c6d48cadcb05fb36|c0c6756341895d729525d6d8ac63867b4673c3d38a3f187e8719d8236d270109) ;;
          *) exit 3 ;;
        esac
        [ -s "$backup" ]
    else
        [ "$(sha hm-core)" = "$original" ]
    fi
    [ -s "$file" ] && [ -s screen26.zip ]
    candidate=$(gzip -dc "$file" | sha256sum)
    [ "${candidate%% *}" = "$digest" ]
    if [ ! -e "$backup" ]; then cp -p hm-core "$backup"; fi
    [ "$(sha "$backup")" = "$original" ]
    sed -e "s/^expected=$old$/expected=$digest/" \
        -e "s/exit25-$old[.]gz/$file/" \
        -e '/^export HM_LX04_CUE_DURING_CAPTURE=/a\
export HM_LX04_SCREEN=1\
(cd "$bundle" \&\& sh viewer26.sh start) || true' "$backup" >"$tmp"
    grep -qx "expected=$digest" "$tmp"
    grep -qx 'export HM_LX04_SCREEN=1' "$tmp"
    grep -Fq 'cd "$bundle" && sh viewer26.sh start' "$tmp"
    grep -Fq "$file" "$tmp"
else
    [ "$(sha "$backup")" = "$original" ]
    grep -qx "expected=$digest" hm-core
    grep -Fq "$file" hm-core
    cp -p "$backup" "$tmp"
fi
chmod 700 "$tmp"
sh -n "$tmp"
sh -n viewer26.sh
archive="$root/screen26-$op-$(date +%s)"
mkdir -m 700 "$archive"
cp -p hm-core "$archive/launcher"
for log in core.log gateway.log; do
    if [ -f "$root/$log" ]; then cp "$root/$log" "$archive/$log"; fi
done
sh "$ctl" stop
if ! mv "$tmp" hm-core; then sh "$ctl" start; exit 4; fi
if [ "$op" = rollback ]; then sh viewer26.sh stop || true; fi
if ! sh "$ctl" start; then
    if [ "$op" != rollback ]; then
        sh "$ctl" stop || true
        sh viewer26.sh stop || true
        cp -p "$backup" hm-core
        sh "$ctl" start
    fi
    exit 5
fi
sh "$ctl" status
