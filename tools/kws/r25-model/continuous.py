"""Continuous synthetic episode probe for the epoch-13 model. No stream resets."""
import argparse
import csv
from pathlib import Path

import numpy as np

from phone_probe import PhoneProbe


def schedule(anchor_ms):
    # Last complete 32-frame hop whose input horizon is within anchor + 200 ms.
    tick = 450 + ((anchor_ms + 200 - 450) // 320)*320
    if tick < 450:
        raise ValueError('anchor too early for a single chunk')
    return tick


def evaluate(probe, signal, anchors):
    encoded = probe.encode(signal)
    for anchor in anchors:
        tick = schedule(anchor)
        for offset in (0, 320):
            end = 8*((tick + offset - 450)//320+1)
            if end > len(encoded):
                raise ValueError('insufficient post-roll')
            window = encoded[max(0,end-48):end]
            if len(window) < 48:
                window = np.pad(window, ((48-len(window),0),(0,0)))
            score = probe.score(window)
            yield anchor, tick+offset, score[0], score[0]-score[1]


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('models')
    parser.add_argument('fbank')
    parser.add_argument('pcm', type=Path)
    parser.add_argument('anchors', type=Path)
    args = parser.parse_args()
    with args.anchors.open(encoding='utf-8-sig',newline='') as f:
        rows = list(csv.DictReader(f))
    if not rows or any(r['origin'] != 'synthetic' for r in rows):
        raise ValueError('synthetic episodes only')
    anchors = [int(r['fed_ms']) for r in rows]
    if anchors != sorted(set(anchors)):
        raise ValueError('expected strictly increasing anchors')
    signal = np.fromfile(args.pcm,'<i2').astype('f')/32768
    probe = PhoneProbe(args.models,args.fbank)
    print('anchor_ms,tick_ms,target,margin_chen')
    for row in evaluate(probe,signal,anchors):
        print(*row, sep=',')
