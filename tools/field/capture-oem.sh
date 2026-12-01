set -eu
umask 077
snapshot() {
    date '+%s.%N'
    dumpsys audio | grep -E -A 8 'STREAM_MUSIC:|Audio Focus stack entries' || :
    dumpsys media.audio_flinger | sed -n '/^Output thread/,/^Input thread/p' | grep -E 'Output thread|Active Tracks|Stream volumes|L dB|Tracks of which|^ *[A-Z]? *[0-9]+ +(yes|no) +[0-9]+' || :
    for status in /proc/asound/card0/pcm*p/sub0/status; do
        if [ "$(head -1 "$status")" = 'state: RUNNING' ]; then
            echo "$status"
            head -3 "$status"
        fi
    done
}
cleanup() {
    kill ${sp:-} ${gp:-} ${cp:-} 2>/dev/null || :
    wait || :
}
trap cleanup EXIT
chmod 700 "$temp/gateway"
HM_DATA_DIR="$temp/data" HM_DISCOVERY_DISABLE=1 HM_BIND=127.0.0.1:32089 HM_GATEWAY_BIND=127.0.0.1:32091 "$core" >"$temp/core.log" 2>&1 & cp=$!
if [ "${wake_trace:-0}" -eq 1 ]; then
    set -- 32091 "$temp/state" "$temp/kws"
else
    set -- 32091 "$temp/state"
fi
set -- "$@" --aec-measure --aec-measure-secs "$seconds"
if [ "${playback_gain:-0}" -eq 1 ]; then set -- "$@" --experimental-playback-gain; fi
if [ "${experimental_barge_in:-0}" -eq 1 ]; then set -- "$@" --experimental-barge-in; fi
"$temp/gateway" "$@" >"$temp/gateway.log" 2>&1 & gp=$!
for attempt in $(seq 1 80); do
    if grep -q 'LX04 AAudio input 16000Hz 3ch' "$temp/gateway.log" && grep -q 'connected to core' "$temp/gateway.log"; then
        echo CAPTURE_READY
        date '+%s.%N'
        break
    fi
    if [ "$attempt" -eq 80 ]; then cat "$temp/gateway.log"; exit 1; fi
    sleep 0.1
done
if [ "${capture_snapshots:-1}" -eq 1 ]; then
    (while :; do snapshot; sleep 0.5; done) >"$temp/audio.log" 2>&1 & sp=$!
fi
for attempt in $(seq 1 "$((seconds + 8))"); do
    if grep -q "measure capture complete (${seconds}s), files closed" "$temp/gateway.log"; then
        cat "$temp/gateway.log"
        exit 0
    fi
    kill -0 "$gp" 2>/dev/null || break
    sleep 1
done
cat "$temp/gateway.log"
exit 1
