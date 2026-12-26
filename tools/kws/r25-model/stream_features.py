"""Tools for reusing the 320-channel epoch-13 encoder outputs."""
from pathlib import Path
import argparse
import csv
import numpy as np

from continuous import schedule
from phone_probe import PhoneProbe


def extract(probe, audio, anchors):
    enc = probe.encode(audio)
    out = []
    for anchor in anchors:
        tick = schedule(anchor)
        end = ((tick-450)//320+1)*8
        if end+8 > len(enc):
            raise ValueError('add enough post-roll for the following 320 ms hop')
        part = enc[max(0, end-48):end+8]
        out.append(np.pad(part, ((max(0,48-end),0),(0,0))))
    return np.stack(out)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('models')
    parser.add_argument('fbank')
    parser.add_argument('manifest', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    probe = PhoneProbe(args.models,args.fbank)
    with args.manifest.open(encoding='utf-8-sig',newline='') as f:
        rows = list(csv.DictReader(f))
    if not rows or len({r['id'] for r in rows}) != len(rows):
        raise ValueError('empty manifest or duplicate ids')
    if any(r['origin'] not in ('synthetic','background') or
           r['label'] not in ('0','1') or not r['group'].strip() or
           (r['origin']=='background' and r['label']=='1') for r in rows):
        raise ValueError('invalid origin, group or label')
    out = np.empty((len(rows),56,320),np.float32)
    episodes = {}
    for i,r in enumerate(rows):
        episodes.setdefault(r['file'],[]).append(i)
    for name,indices in episodes.items():
        file = args.manifest.parent/name
        if file.suffix not in ('.s16','.s16le','.raw') or file.stat().st_size % 2:
            raise ValueError('mono PCM16 expected')
        signal = np.fromfile(file,'<i2').astype('f')/32768
        out[indices] = extract(probe, signal, [int(rows[i]['fed_ms']) for i in indices])
    np.savez(args.out,x=out,g=[r['group'] for r in rows],
             y=[int(r['label']) for r in rows],ids=[r['id'] for r in rows])


if __name__ == '__main__':
    main()
