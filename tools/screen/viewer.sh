#!/system/bin/sh
# Run from the active release directory. The viewer is optional.
set -eu
umask 077
run=/dev/lx04-mate-screen
name=lx04-mate-ui
case "${1:-}" in
stop)
    if [ -s "$run/viewer.pid" ]; then
        pid=$(cat "$run/viewer.pid")
        case "$pid" in ''|*[!0-9]*) exit 3 ;; esac
        if [ "$(pidof "$name" || true)" = "$pid" ]; then
            kill "$pid"
        fi
    fi
    ;;
start)
    [ -f "$PWD/screen26.zip" ] || exit 2
    if pidof "$name" >/dev/null; then exit 0; fi
    if [ ! -d "$run" ]; then mkdir -m 700 "$run"; fi
    [ ! -L "$run" ] && [ "$(stat -c '%u:%a' "$run")" = '0:700' ] || exit 4
    rm -f "$run/ui.sock"
    export CLASSPATH="$PWD/screen26.zip"
    nohup app_process /system/bin --nice-name="$name" mate.screen.MateScreen </dev/null >/dev/null 2>&1 &
    echo $! >"$run/viewer.pid"
    ;;
*) exit 2 ;;
esac
