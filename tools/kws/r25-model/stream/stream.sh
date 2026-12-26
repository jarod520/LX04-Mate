#!/system/bin/sh
set -eu
here=$(pwd)
k=$1
unset MATE_MARGIN_FILE
case "$2" in
  base) export LD_LIBRARY_PATH="$k";unset MATE_REPLAY_MS;;
  compare) export LD_LIBRARY_PATH="$here:$k";unset MATE_REPLAY_MS;;
  probe) export LD_LIBRARY_PATH="$here:$k";export MATE_REPLAY_MS="$3";;
  margin) export LD_LIBRARY_PATH="$here:$k";export MATE_REPLAY_MS="$3";export MATE_MARGIN_FILE="$here/margin.bin";;
  *) exit 2;;
esac
cd "$k/mate-r1"
exec nice -n 10 ../hm-kws.real \
    --tokens ../model-astra3m16-trial-20261214/tokens.txt \
    --encoder ../model-astra3m16-trial-20261214/encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx \
    --decoder ../model-astra3m16-trial-20261214/decoder-epoch-13-avg-2-chunk-16-left-64.onnx \
    --joiner ../model-astra3m16-trial-20261214/joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx \
    --keywords-file kw.txt --name lx04-mate \
    --threshold 0.02 --score 4.0 --l2-threshold 0.0 --l2-score 2.2 \
    --min-wake-ms 400 --max-wake-ms 3200 --max-token-gap-ms 2000 --l2-min-tokens 7 \
    --trailing-blanks 1