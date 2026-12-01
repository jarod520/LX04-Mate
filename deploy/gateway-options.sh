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
exec "$bundle/lx04-mate-gateway.bin" "$@"
