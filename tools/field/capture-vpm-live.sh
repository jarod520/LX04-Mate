set -eu
cd "$1"
runner=$2
umask 077
chmod 700 capture vpm
mkfifo record.pcm processed.pcm
pidof MiVpmService > before.log
pidof xiaonexus-resident >> before.log
# Keep a writer open while KWS loads and until VPM drains its final buffers.
exec 3<>processed.pcm
timeout 65 "$runner" <processed.pcm 3>&- >kws.jsonl 2>kws.log &
kws=$!
for n in $(seq 1 25); do
    if grep -q '"event":"ready"' kws.jsonl; then break; fi
    kill -0 "$kws" || exit 7
    sleep 1
done
grep -q '"event":"ready"' kws.jsonl
timeout 30 ./vpm --stock-start --live-fifo 3>&- >vpm.log 2>&1 &
vpm=$!
timeout 27 ./capture input-record record.pcm 3>&-
wait "$vpm"
exec 3>&-
wait "$kws"
pidof MiVpmService > after.log
pidof xiaonexus-resident >> after.log
cmp before.log after.log
