#!/system/bin/sh
set -eu
umask 077
root=/data/adb/lx04-mate
ctl=$root/matectl
hook=/data/adb/service.d/lx04-mate.sh

fail() { printf '%s\n' "$*" >&2; exit 1; }
valid_id() { case "$1" in ''|.*|*[!A-Za-z0-9._-]*) return 1;; esac; }

release_ready() {
    dir=$1
    for file in hm-core lx04-mate-gateway kws/hm-kws kws/run.sh \
        kws/kw.txt kws/libonnxruntime.so kws/libsherpa-onnx-c-api.so \
        kws/model/tokens.txt kws/model/encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx \
        kws/model/decoder-epoch-13-avg-2-chunk-16-left-64.onnx \
        kws/model/joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx; do
        [ -s "$dir/$file" ] || fail "missing release file: $file"
    done
}

running() {
    [ -f "$root/runtime.pid" ] || return 1
    read -r pid < "$root/runtime.pid" || return 1
    case "$pid" in ''|*[!0-9]*) return 1;; esac
    [ "$pid" -gt 1 ] || return 1
    # The supervisor is the leader of the dedicated setsid process group.
    proc_stat=$(cat "/proc/$pid/stat" 2>/dev/null) || return 1
    set -- ${proc_stat##*) }
    [ "${3:-}" = "$pid" ] || return 1
    {
        IFS= read -r -d '' executable && IFS= read -r -d '' script && IFS= read -r -d '' action
    } 2>/dev/null < "/proc/$pid/cmdline" || return 1
    [ "$executable" = /system/bin/sh ] && [ "$script" = "$ctl" ] && [ "$action" = run ]
}

run_service() {
    flock -xn 8 || exit 0
    release=$(cat "$root/active")
    valid_id "$release" || fail 'invalid active release'
    bundle=$root/releases/$release
    release_ready "$bundle"
    mkdir -p "$root/data" "$root/gateway-state"
    core_pid= gateway_pid=
    cleanup() {
        if [ -n "$gateway_pid" ]; then kill "$gateway_pid" 2>/dev/null || :; fi
        if [ -n "$core_pid" ]; then kill "$core_pid" 2>/dev/null || :; fi
        wait || :
        rm -f "$root/runtime.pid"
    }
    trap cleanup EXIT
    trap 'exit 0' TERM INT
    printf '%s\n' "$$" > "$root/runtime.pid"
    while :; do
        HM_DISCOVERY_DISABLE=1 HM_DATA_DIR="$root/data" HM_BIND=127.0.0.1:31889 \
            HM_GATEWAY_BIND=127.0.0.1:31891 "$bundle/hm-core" > "$root/core.log" 2>&1 8>&- &
        core_pid=$!
        "$bundle/lx04-mate-gateway" 31891 "$root/gateway-state" "$bundle/kws" > "$root/gateway.log" 2>&1 8>&- &
        gateway_pid=$!
        while kill -0 "$core_pid" 2>/dev/null && kill -0 "$gateway_pid" 2>/dev/null; do sleep 2; done
        kill "$core_pid" "$gateway_pid" 2>/dev/null || :
        wait "$core_pid" "$gateway_pid" 2>/dev/null || :
        core_pid= gateway_pid=
        sleep 5
    done
}

[ "$(id -u)" = 0 ] || fail 'root required'
[ "$(getprop ro.product.model)" = LX04 ] || fail 'LX04 required'
command=${1:-status}
if [ "$command" = run ]; then run_service 8>"$root/runtime.lock"; exit; fi
manage() {
flock -x 9
case "$command" in
    publish)
        release=${2:-}
        valid_id "$release" || fail 'invalid release id'
        stage=$root/incoming/$release
        release_ready "$stage"
        [ ! -e "$root/releases/$release" ] || fail 'release already exists'
        chmod 700 "$stage/hm-core" "$stage/lx04-mate-gateway" "$stage/kws/run.sh" "$stage/kws/hm-kws"
        mv "$stage" "$root/releases/$release"
        ;;
    activate)
        release=${2:-}
        valid_id "$release" || fail 'invalid release id'
        running && fail 'stop the service before activating another release'
        release_ready "$root/releases/$release"
        printf '%s\n' "$release" > "$root/active.next"
        mv "$root/active.next" "$root/active"
        ;;
    start)
        if running; then exit 0; fi
        release=$(cat "$root/active")
        valid_id "$release" || fail 'invalid active release'
        release_ready "$root/releases/$release"
        setsid /system/bin/sh "$ctl" run </dev/null > "$root/supervisor.log" 2>&1 9>&- &
        attempt=0
        until running; do
            [ "$attempt" -lt 5 ] || fail 'supervisor failed to start'
            sleep 1
            attempt=$((attempt + 1))
        done
        ;;
    stop)
        if ! running; then rm -f "$root/runtime.pid"; exit 0; fi
        kill -TERM -- "-$pid"
        attempt=0
        while running; do
            [ "$attempt" -lt 10 ] || fail 'supervisor failed to stop'
            sleep 1
            attempt=$((attempt + 1))
        done
        rm -f "$root/runtime.pid"
        ;;
    status)
        if [ -f "$root/active" ]; then printf 'release=%s\n' "$(cat "$root/active")"; fi
        if running; then printf 'running=%s\n' "$pid"; else printf 'stopped\n'; fi
        if [ -f "$hook" ]; then printf 'boot=enabled\n'; else printf 'boot=disabled\n'; fi
        ;;
    enable-boot)
        [ -f "$root/active" ] || fail 'activate a release first'
        command -v magisk >/dev/null && [ -d /data/adb/service.d ] || fail 'Magisk service.d unavailable'
        if [ -e "$hook" ]; then cmp -s "$root/boot.sh" "$hook" || fail 'boot hook already exists'; exit 0; fi
        cp "$root/boot.sh" "$root/boot.next"
        chmod 700 "$root/boot.next"
        mv "$root/boot.next" "$hook"
        ;;
    disable-boot)
        if [ -e "$hook" ]; then
            cmp -s "$root/boot.sh" "$hook" || fail 'boot hook differs from shipped file'
            rm "$hook"
        fi
        ;;
    *) fail 'usage: matectl {publish RELEASE|activate RELEASE|start|stop|status|enable-boot|disable-boot}';;
esac
}
manage "$@" 9>"$root/manage.lock"
