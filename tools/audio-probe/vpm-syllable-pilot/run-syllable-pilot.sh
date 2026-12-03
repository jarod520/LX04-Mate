#!/system/bin/sh
set -eu
cd "$1"
mkdir -p extracted
for source in incoming/*.pcm; do
  name=${source##*/}
  name=${name%.pcm}
  mkdir -p "extracted/$name"
  if [ -e "extracted/$name/finished" ]; then continue; fi
  ln -sf "$source" record.pcm
  rm -f processed.pcm
  ./probe --stock-start --config-dir ./hrsc >"extracted/$name/probe.log" 2>&1
  for f in features/amfeat_*.txt; do
    if [ -f "$f" ]; then mv "$f" "extracted/$name/"; fi
  done
  touch "extracted/$name/finished"
  printf '%s\n' "$name"
done
