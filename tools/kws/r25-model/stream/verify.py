"""Verify the three logs from the 15-second synthetic smoke test."""
import json
import math
from pathlib import Path
import statistics
import sys

EXPECTED = [2050,2370,7170,7490,11650,11970]


def parse(path, enabled):
    events = []
    samples = []
    scores = []
    for line in path.read_text('utf-8-sig').splitlines():
        if line.startswith('{'):
            obj = json.loads(line)
            if obj['event']=='keyword':
                events.append((obj['keyword'],obj['fed_samples']))
            if obj['event']=='exit':
                samples.append(obj['fed_samples'])
        elif line.startswith('[mate-replay] '):
            row = list(map(float,line.split()[1:]))
            if (len(row)!=7 or not all(map(math.isfinite,row)) or row[0]!=row[1]
                    or min(row[4:])<0 or row[-1]<row[4]+row[5]-.02):
                raise ValueError('invalid timing row')
            scores.append(row)
    if samples != [240000] or events != [('你好小智',120320)]:
        raise ValueError('unexpected input length or primary event')
    if [row[0] for row in scores] != (EXPECTED if enabled else []):
        raise ValueError('unexpected schedule or extra scores')
    return scores


if __name__ == '__main__':
    if len(sys.argv)!=4:
        raise SystemExit('usage: verify.py base.log compare.log probe.log')
    parse(Path(sys.argv[1]),False)
    parse(Path(sys.argv[2]),False)
    rows = parse(Path(sys.argv[3]),True)
    print('samples=240000 primary_hit=120320 runs=3')
    for label,values in zip(('prepare','join','total'),list(zip(*rows))[4:]):
        print(label, 'ms', 'min', min(values), 'median', statistics.median(values),
              'max', max(values))
