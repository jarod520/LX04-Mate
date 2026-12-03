#!/system/bin/sh
set -eu
umask 077
root=/data/adb/lx04-mate
ctl=$root/matectl
hook=/data/adb/service.d/lx04-mate.sh
pin=$root/xiaoai-pinned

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
        LX04_SWITCH_KEYWORDS="$root/gateway-state/lx04-switch-keywords.txt" \
        LX04_OTA_PENDING="$root/ota.pending" \
        "$bundle/lx04-mate-gateway" 31891 "$root/gateway-state" "$bundle/kws" > "$root/gateway.log" 2>&1 8>&- &
        gateway_pid=$!
        while kill -0 "$core_pid" 2>/dev/null && kill -0 "$gateway_pid" 2>/dev/null; do sleep 2; done
        kill "$core_pid" "$gateway_pid" 2>/dev/null || :
        gateway_status=0
        wait "$gateway_pid" 2>/dev/null || gateway_status=$?
        wait "$core_pid" 2>/dev/null || :
        if [ "$gateway_status" -eq 80 ] && [ ! -e "$root/ota.pending" ]; then
            : > "$pin"
            return 0
        fi
        core_pid= gateway_pid=
        sleep 5
    done
}

publish_release() {
    local release=$1 stage
    valid_id "$release" || fail 'invalid release id'
    stage=${2:-$root/incoming/$release}
    release_ready "$stage"
    [ ! -e "$root/releases/$release" ] || fail 'release already exists'
    chmod 700 "$stage/hm-core" "$stage/lx04-mate-gateway" "$stage/kws/run.sh" "$stage/kws/hm-kws"
    mv "$stage" "$root/releases/$release"
}

activate_release() {
    local release=$1
    valid_id "$release" || fail 'invalid release id'
    if running; then fail 'stop the service before activating another release'; fi
    release_ready "$root/releases/$release"
    printf '%s\n' "$release" > "$root/active.next"
    mv "$root/active.next" "$root/active"
}

start_service() {
    local release attempt
    if running; then return 0; fi
    release=$(cat "$root/active") || return 1
    valid_id "$release" || fail 'invalid active release'
    release_ready "$root/releases/$release"
    # Replace the file so a retiring child can only write to its old inode.
    : > "$root/gateway.log.next" || return 1
    mv -f "$root/gateway.log.next" "$root/gateway.log" || return 1
    setsid /system/bin/sh "$ctl" run </dev/null > "$root/supervisor.log" 2>&1 9>&- &
    attempt=0
    until running; do
        [ "$attempt" -lt 5 ] || return 1
        sleep 1
        attempt=$((attempt + 1))
    done
}

stop_service() {
    local attempt
    if ! running; then rm -f "$root/runtime.pid"; return; fi
    kill -TERM -- "-$pid"
    attempt=0
    while running; do
        [ "$attempt" -lt 10 ] || fail 'supervisor failed to stop'
        sleep 1
        attempt=$((attempt + 1))
    done
    rm -f "$root/runtime.pid"
}

require_no_ota() {
    [ ! -e "$root/ota.pending" ] || fail 'OTA recovery required. Run matectl start.'
}

recover_ota() {
    local previous candidate committed state backup=$root/ota.backup
    [ -f "$root/ota.pending" ] || return 0
    read -r previous candidate < "$root/ota.pending"
    valid_id "$previous" && valid_id "$candidate" || fail 'invalid OTA recovery record'
    case "${candidate#ota-}" in "$candidate"|''|*[!0-9]*) fail 'invalid OTA recovery serial';; esac
    [ "$previous" != "$candidate" ] || fail 'invalid OTA recovery releases'
    committed=$(cat "$root/ota.installed" 2>/dev/null || :)
    if [ "$committed" != "$candidate" ]; then
        for state in data gateway-state; do
            [ -d "$backup/$state" ] || fail 'OTA state backup missing'
        done
        stop_service
        activate_release "$previous"
        # Free failed release files before restoring the saved state.
        rm -rf "$root/releases/$candidate" "$root/ota.stage"
        for state in data gateway-state; do
            # Keep the snapshot intact so recovery can resume after a reboot.
            rm -rf "$root/$state"
            cp -a "$backup/$state" "$root/$state"
        done
    fi
    sync
    rm -f "$root/ota.pending"
    sync
    rm -rf "$backup" "$root/ota.stage"
}

wait_for_ota_health() {
    local bundle=$1 attempt=0 ready=0 limit=35 kws_ready='[kws] sidecar ready'
    if [ -f "$bundle/kws/parallel-first-pass" ]; then
        limit=65
    elif [ -f "$bundle/gateway-dual-kws" ] || [ -f "$bundle/soft-reference.f32" ]; then
        limit=65
        kws_ready='[kws-dual] both sidecars ready'
    fi
    while [ "$attempt" -lt "$limit" ]; do
        if [ -f "$bundle/lx04-vpm-worker" ] &&
           grep -Eq '\[vpm\] (cannot start worker|worker stalled or exited|spatial worker unavailable)' "$root/gateway.log" 2>/dev/null; then
            printf '%s\n' 'OTA candidate VPM fell back to the original KWS audio' >&2
            return 1
        fi
        if running && grep -Fq '[firmware] connected to core' "$root/gateway.log" &&
           grep -Fq "$kws_ready" "$root/gateway.log" &&
           "$root/lx04-ota" health >/dev/null 2>&1 &&
           { [ ! -f "$bundle/lx04-vpm-worker" ] ||
             grep -Eq '^\[vpm\] submitted=[1-9][0-9]* received=[1-9][0-9]* queued_frames=[0-9]+$' "$root/gateway.log"; }; then
            ready=$((ready + 1))
            if [ "$ready" -ge 3 ]; then return 0; fi
        else
            ready=0
        fi
        attempt=$((attempt + 1))
        sleep 1
    done
    return 1
}

ota_prerequisites() {
    require_no_ota
    [ -x "$root/lx04-ota" ] && [ -s "$root/ota.pub" ] || fail 'OTA tool or trusted key missing'
}

ota_floor() {
    local receipt serial
    if [ ! -f "$root/ota.installed" ]; then printf '0\n'; return; fi
    receipt=$(cat "$root/ota.installed") || return 1
    serial=${receipt#ota-}
    case "$serial" in ''|"$receipt"|*[!0-9]*) fail 'invalid OTA receipt';; esac
    printf '%s\n' "$serial"
}

update_ota() (
    tag=$1
    [ -n "$tag" ] || fail 'OTA release tag required'
    ota_prerequisites
    floor=$(ota_floor)
    # The management lock serializes downloads and clears interrupted attempts.
    rm -rf "$root/ota.download"
    trap 'rm -rf "$root/ota.download"' EXIT
    "$root/lx04-ota" fetch "$root/ota.pub" "$floor" "$tag" "$root/ota.download" >/dev/null
    apply_ota "$root/ota.download" discard-download
)

ota_snapshot_space() {
    local blocks block_size available required=64 state size usage
    usage=$(stat -f -c '%a %S' "$root") || return 1
    read -r blocks block_size <<EOF
$usage
EOF
    case "$blocks:$block_size" in :*|*:|*[!0-9:]*) return 1;; esac
    [ "$block_size" -gt 0 ] || return 1
    available=$((blocks * block_size / 1024))
    for state in data gateway-state; do
        [ -d "$root/$state" ] || continue
        usage=$(du -sk "$root/$state") || return 1
        read -r size _ <<EOF
$usage
EOF
        case "$size" in ''|*[!0-9]*) return 1;; esac
        required=$((required + size))
    done
    if [ "$available" -lt "$required" ]; then
        printf 'Insufficient OTA snapshot space (available %s KiB, estimate %s KiB)\n' "$available" "$required" >&2
        return 1
    fi
}

apply_ota() {
    local source=$1 download_policy=${2:-} previous candidate floor was_running=0 backup=$root/ota.backup
    [ -n "$source" ] || fail 'download directory required'
    ota_prerequisites
    previous=$(cat "$root/active")
    valid_id "$previous" || fail 'invalid active release'
    release_ready "$root/releases/$previous"
    floor=$(ota_floor)
    rm -rf "$root/ota.stage"
    mkdir "$root/ota.stage"
    if ! candidate=$("$root/lx04-ota" stage "$root/ota.pub" "$floor" "$source" "$root/ota.stage"); then
        rm -rf "$root/ota.stage"
        fail 'OTA archive verification or staging failed'
    fi
    if [ -e "$root/releases/$candidate" ] || [ -L "$root/releases/$candidate" ]; then
        rm -rf "$root/ota.stage"
        fail 'release already exists'
    fi
    # The verified, unpacked candidate is ready. Reclaim the update-owned
    # archive before measuring the space available for the state snapshot.
    if [ "$download_policy" = discard-download ] && ! rm -f "$root/ota.download/lx04-mate.tar.gz"; then
        rm -rf "$root/ota.stage"
        fail 'could not free OTA download space'
    fi
    if ! ota_snapshot_space; then
        rm -rf "$root/ota.stage"
        fail 'OTA stopped before switching releases: could not reserve snapshot space'
    fi
    if running; then was_running=1; fi
    stop_service
    rm -rf "$backup"
    if ! mkdir -p "$backup" "$root/data" "$root/gateway-state" ||
       ! cp -a "$root/data" "$root/gateway-state" "$backup/"; then
        rm -rf "$backup" "$root/ota.stage"
        if [ "$was_running" = 1 ]; then start_service; fi
        fail 'could not snapshot Mate state'
    fi
    printf '%s %s\n' "$previous" "$candidate" > "$root/ota.pending.next"
    sync
    mv "$root/ota.pending.next" "$root/ota.pending"
    sync
    publish_release "$candidate" "$root/ota.stage/$candidate"
    activate_release "$candidate"
    if start_service && wait_for_ota_health "$root/releases/$candidate"; then
        if [ "$was_running" = 0 ]; then stop_service; fi
        printf '%s\n' "$candidate" > "$root/ota.installed.next"
        sync
        mv "$root/ota.installed.next" "$root/ota.installed"
        recover_ota
        printf 'installed %s\n' "$candidate"
    else
        recover_ota
        if [ "$was_running" = 1 ]; then start_service; fi
        fail "OTA health check failed. Restored $previous"
    fi
}

[ "$(id -u)" = 0 ] || fail 'root required'
[ "$(getprop ro.product.model)" = LX04 ] || fail 'LX04 required'
command=${1:-status}
if [ "$command" = run ]; then run_service 8>"$root/runtime.lock"; exit; fi
manage() {
flock -x 9
case "$command" in
    publish) require_no_ota; publish_release "${2:-}" ;;
    activate) require_no_ota; activate_release "${2:-}" ;;
    start)
        recover_ota
        if [ ! -f "$pin" ]; then start_service; fi
        ;;
    pin-xiaoai)
        require_no_ota
        : > "$pin"
        stop_service
        ;;
    resume)
        recover_ota
        start_service
        rm -f "$pin"
        ;;
    stop) stop_service ;;
    ota-update) update_ota "${2:-}" ;;
    ota-apply) apply_ota "${2:-}" ;;
    status)
        if [ -f "$root/active" ]; then printf 'release=%s\n' "$(cat "$root/active")"; fi
        if running; then printf 'running=%s\n' "$pid"; else printf 'stopped\n'; fi
        if [ -f "$hook" ]; then printf 'boot=enabled\n'; else printf 'boot=disabled\n'; fi
        if [ -f "$pin" ]; then printf 'mode=xiaoai-pinned\n'; fi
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
    *) fail 'usage: matectl {publish RELEASE|activate RELEASE|start|stop|pin-xiaoai|resume|status|enable-boot|disable-boot|ota-update TAG|ota-apply DOWNLOAD_DIRECTORY}';;
esac
}
manage "$@" 9>"$root/manage.lock"
