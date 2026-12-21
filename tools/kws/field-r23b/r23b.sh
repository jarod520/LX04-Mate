#!/system/bin/sh
set -eu
cd "$(dirname "$0")"
export LD_LIBRARY_PATH="$PWD${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export LOCAL_ONNX_PATH="$PWD/encoder_nonstream_int8.onnx"
export RMS_THRESHOLD="0.085"
export VERIFIER_THRESHOLD_QUIET="0.5"
export VERIFIER_THRESHOLD_TV="0.8"
export DEDUP_MS="1000"
export RMS_FLOOR="0.0015"
export RUN6_OFF="1"
export RUN6_ON_RMS="0.005"
export RUN6_OFF_RMS="0.002"
export MATE_GATE_PID=$$
cd mate-r1
export VERIFIER_SEG_MS=1760
# Map the gateway baseline to this model's tuned value. Preserve other overrides.
case "${KWS_THRESHOLD:-}" in
    ''|0.07|0.070|0.0700|0.070000) KWS_THRESHOLD=0.02 ;;
esac
exec ./gate-r23b \
    --tokens ../model-astra3m16-trial-20261214/tokens.txt \
    --encoder ../model-astra3m16-trial-20261214/encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx \
    --decoder ../model-astra3m16-trial-20261214/decoder-epoch-13-avg-2-chunk-16-left-64.onnx \
    --joiner ../model-astra3m16-trial-20261214/joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx \
    --keywords-file kw.txt --name lx04-mate \
    --threshold "${KWS_THRESHOLD:-0.02}" --score "${KWS_SCORE:-4.0}" \
    --l2-threshold "${KWS_L2_THRESHOLD:-0.0}" --l2-score "${KWS_L2_SCORE:-2.20}" \
    --min-wake-ms "${KWS_MIN_WAKE_MS:-400}" --max-wake-ms "${KWS_MAX_WAKE_MS:-3200}" \
    --max-token-gap-ms "${KWS_MAX_TOKEN_GAP_MS:-2000}" --l2-min-tokens "${KWS_L2_MIN_TOKENS:-7}" \
    --trailing-blanks 1
