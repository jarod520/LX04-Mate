set -eu
cd "$1"
mode="$2"
chmod 700 audio-probe
snapshot() {
    for f in /proc/asound/card0/pcm*/sub0/status; do
        state=$(sed -n '1p' "$f")
        [ "$state" = closed ] && continue
        printf '%s %s\n' "${f%/sub0/status}" "$(sed -n '1,3p' "$f" | tr '\n' ' ')"
    done
}
printf 'BEFORE\n'
snapshot
ps -A | grep xiaonexus || true
if [ "$mode" = duplex ] || [ "$mode" = duplex3 ] || [ "$mode" = alignment ] || [ "$mode" = aec ] || [ "$mode" = cue ]; then
    input_mode=input
    output_mode=output
    if [ "$mode" = duplex3 ]; then input_mode=input3; fi
    if [ "$mode" = cue ]; then input_mode=input3; output_mode=cue; fi
    if [ "$mode" = alignment ]; then input_mode=input-align; output_mode=output-noise; fi
    if [ "$mode" = aec ]; then input_mode=input-aec; output_mode=output-aec; fi
    /system/bin/timeout 17 ./audio-probe "$input_mode" >input.log 2>&1 &
    input_pid=$!
    sleep 0.8
    /system/bin/timeout 16 ./audio-probe "$output_mode" >probe.log 2>&1 &
else
    case "$mode" in
        near)       /system/bin/timeout 16 ./audio-probe input-aec >probe.log 2>&1 & ;;
        coexist)    /system/bin/timeout 35 ./audio-probe input-coexist >probe.log 2>&1 & ;;
        *)          /system/bin/timeout 7 ./audio-probe "$mode" >probe.log 2>&1 & ;;
    esac
fi
runner_pid=$!
sleep 0.5
printf 'DURING\n'
snapshot
if [ "$mode" = input ] || [ "$mode" = input3 ] || [ "$mode" = near ] || [ "$mode" = coexist ]; then
    dumpsys media.audio_flinger | grep -E 'Sample rate|Audio source|Input device|Active Tracks|Silenced' | head -25
else
    for f in /proc/asound/card0/pcm*p/sub0/hw_params; do
        state=$(sed -n '1p' "$f")
        [ "$state" = closed ] && continue
        printf '%s\n' "$f"
        cat "$f"
    done
    dumpsys media.audio_flinger | grep -E -A 3 'Output thread|Output device|Stream volumes in dB|Tracks of which' | sed -n '1,48p'
    if [ "$mode" = cue ]; then
        dumpsys audio | grep -A 2 -E 'Audio Focus stack entries|ducked players piids|muted player piids'
    fi
fi
rc=0
wait "$runner_pid" || rc=$?
cat probe.log
if [ "$mode" = duplex ] || [ "$mode" = duplex3 ] || [ "$mode" = alignment ] || [ "$mode" = aec ] || [ "$mode" = cue ]; then
    wait "$input_pid" || rc=$?
    cat input.log
fi
printf 'AFTER\n'
snapshot
ps -A | grep xiaonexus || true
if [ "$mode" != input ]; then
    sleep 3.5
    printf 'AFTER_STANDBY\n'
    snapshot
fi
exit "$rc"
