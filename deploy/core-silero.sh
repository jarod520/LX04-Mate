#!/system/bin/sh
set -eu
bundle=${0%/*}
[ -s "$bundle/silero_vad.onnx" ] || { echo 'Missing release Silero model' >&2; exit 1; }
export HM_SILERO_VAD="$bundle/silero_vad.onnx"
exec "$bundle/hm-core.bin" "$@"
