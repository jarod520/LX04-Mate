#!/system/bin/sh
set -eu
cd "$(dirname "$0")"
export LD_LIBRARY_PATH="$PWD${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
keywords=kw.txt
name=lx04-mate
if [ "${LX04_KWS_VPM_PEER:-0}" = 1 ]; then
    name=lx04-vpm-peer
elif [ -n "${LX04_SWITCH_KEYWORDS:-}" ]; then
    umask 077
    # Core owns kw.txt and may replace it on a keyword reload.
    { sed '/@切换小爱[[:space:]]*$/d' kw.txt; printf '\nq iè h uàn x iǎo ài @切换小爱\n'; } > "$LX04_SWITCH_KEYWORDS.next"
    mv "$LX04_SWITCH_KEYWORDS.next" "$LX04_SWITCH_KEYWORDS"
    keywords=$LX04_SWITCH_KEYWORDS
fi
set --
if [ "${LX04_KWS_PAIRED_INPUT:-0}" = 1 ]; then
    export LX04_KWS_ASYNC_REVIEW=1
    if [ -f parallel-first-pass ]; then
        export LX04_KWS_TEST_TWO_STREAMS=parallel
    fi
    set -- --paired-input=1
fi
exec ./hm-kws "$@" \
    --tokens model/tokens.txt \
    --encoder model/encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx \
    --decoder model/decoder-epoch-13-avg-2-chunk-16-left-64.onnx \
    --joiner model/joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx \
    --keywords-file "$keywords" --name "$name" \
    --threshold "${KWS_THRESHOLD:-0.07}" --score "${KWS_SCORE:-4.0}" \
    --l2-threshold "${KWS_L2_THRESHOLD:-0.0}" --l2-score "${KWS_L2_SCORE:-2.20}" \
    --min-wake-ms "${KWS_MIN_WAKE_MS:-400}" --max-wake-ms "${KWS_MAX_WAKE_MS:-1400}" \
    --max-token-gap-ms "${KWS_MAX_TOKEN_GAP_MS:-380}" --l2-min-tokens "${KWS_L2_MIN_TOKENS:-7}" \
    --trailing-blanks 0
