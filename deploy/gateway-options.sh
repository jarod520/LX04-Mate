#!/system/bin/sh
set -eu
bundle=${0%/*}
if [ -f "$bundle/gateway-playback-gain" ]; then
    set -- "$@" --experimental-playback-gain
fi
if [ -f "$bundle/gateway-aec-gain" ]; then
    read -r LX04_AEC_GAIN < "$bundle/gateway-aec-gain"
    case "$LX04_AEC_GAIN" in
        1|8|16|32|64) ;;
        *) printf '%s\n' 'Invalid LX04 AEC gain in release' >&2; exit 1 ;;
    esac
    export LX04_AEC_GAIN
    set -- "$@" --aec
fi
if [ -x "$bundle/lx04-vpm-worker" ]; then
    set -- "$@" --experimental-vpm "$bundle/lx04-vpm-worker"
fi
if [ -f "$bundle/kws/parallel-first-pass" ] && [ ! -f "$bundle/soft-reference.f32" ]; then
    printf '%s\n' 'Parallel KWS requires the LX04 spatial profile' >&2
    exit 1
fi
if [ -f "$bundle/gateway-dual-kws" ] || [ -f "$bundle/soft-reference.f32" ]; then
    if [ ! -x "$bundle/lx04-vpm-worker" ] || [ ! -f "$bundle/gateway-aec-gain" ]; then
        printf '%s\n' 'Dual KWS requires the LX04 VPM worker and AEC gain' >&2
        exit 1
    fi
    export KWS_L2_THRESHOLD=0.045 KWS_MAX_TOKEN_GAP_MS=420
    if [ -f "$bundle/soft-reference.f32" ]; then
        set -- "$@" --experimental-spatial-kws "$bundle/soft-reference.f32"
        if [ -f "$bundle/kws/parallel-first-pass" ]; then
            set -- "$@" --spatial-parallel-kws
        elif [ "${LX04_SPATIAL_PAIRED_REVIEW:-0}" = 1 ]; then
            set -- "$@" --experimental-spatial-paired-review
        fi
    else
        set -- "$@" --experimental-dual-kws
    fi
fi
exec "$bundle/lx04-mate-gateway.bin" "$@"
