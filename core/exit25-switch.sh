#!/system/bin/sh
# Device-local LX04 test only. Run from the service root.
set -eu
umask 077
root=$(pwd)
ctl=$root/matectl
op=$1
release=$2
digest=$3
case "$op" in apply|rollback) ;; *) exit 2 ;; esac
case "$release" in ''|.*|*[!A-Za-z0-9._-]*) exit 2 ;; esac
case "$digest" in *[!0-9a-f]*) exit 2 ;; esac
[ "${#digest}" = 64 ]
[ "$(cat active)" = "$release" ]
[ ! -e ota.pending ] && [ ! -e xiaoai-pinned ] || exit 3
dir=$root/releases/$release
cd "$dir"
[ -f field-data/.seeded ]
[ -f hm-session.gz ]
[ -x kws/mate-r1/gate-r25 ]
old=a5cd55923cf8f0ba5afd51f125aade98fa1c8c6719360c75fee04df5ccba1198
backup=hm-core.before-exit25
file=exit25-$digest.gz
tmp=hm-core.exit25-stage
launcher_digest(){
    h=$(sha256sum "$1")
    printf '%s' "${h%% *}"
}
original=96ffad85db110eeb82380d130d97eb751e14304fa3cfbe119008611f06dd3529
[ ! -e "$tmp" ]
if [ "$op" = apply ]; then
    [ "$(launcher_digest hm-core)" = "$original" ]
    [ -f "$file" ]
    candidate=$(gzip -dc "$file" | sha256sum)
    [ "${candidate%% *}" = "$digest" ]
    if [ ! -e "$backup" ]; then cp -p hm-core "$backup"; fi
    [ "$(launcher_digest "$backup")" = "$original" ]
    sed -e "s/^expected=$old$/expected=$digest/" -e "s/hm-session[.]gz/$file/" "$backup" >"$tmp"
    grep -qx "expected=$digest" "$tmp"
    grep -q "$file" "$tmp"
else
    [ "$(launcher_digest "$backup")" = "$original" ]
    grep -qx "expected=$digest" hm-core
    cp -p "$backup" "$tmp"
fi
chmod 700 "$tmp"
sh -n "$tmp"
sh "$ctl" stop
# Preserve the pre-restart diagnostic logs within the protected device directory.
archive=$root/exit25-$op-$(date +%s)
mkdir -m 700 "$archive" || { sh "$ctl" start; exit 4; }
for log in core.log gateway.log; do
    if [ -f "$root/$log" ]; then
        cp "$root/$log" "$archive/$log" || { sh "$ctl" start; exit 4; }
    fi
done
mv "$tmp" hm-core || { sh "$ctl" start; exit 4; }
sh "$ctl" start
sh "$ctl" status
