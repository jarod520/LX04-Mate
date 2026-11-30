#!/system/bin/sh
set -eu
bundle=${0%/*}
if [ -f "$bundle/silero_vad.onnx" ]; then
    export HM_SILERO_VAD="$bundle/silero_vad.onnx"
fi
if [ -d "$bundle/web" ]; then
    export HM_WEB_DIR="$bundle/web"
fi
exec "$bundle/hm-core.bin" "$@"
