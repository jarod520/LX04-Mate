"""Check paired replay measurements without displaying transcript or raw input."""
import argparse
import math
from pathlib import Path
import re

from background_check import check


def paired(path, samples):
    reviews = check(path, samples)
    pairs = []
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if not line.startswith('[white25]'):
            continue
        m = re.fullmatch(r'\[white25\] route=(-?\d+) plain=(\S+) white=(\S+)', line)
        if not m:
            raise ValueError('invalid pair')
        pairs.append((int(m[1]), float(m[2]), float(m[3])))
    if len(pairs) != len(reviews):
        raise ValueError('pair count mismatch')
    result = []
    for (route, plain, white), (_, original, decision, value, ms) in zip(pairs, reviews):
        if route != original or white != value or not math.isfinite(plain):
            raise ValueError('unmatched scores')
        if max(abs(plain), abs(white)) > 1.00001:
            raise ValueError('invalid similarity')
        flag = route == 4 and decision == 'accept' and plain < .47 and white < .38
        result.append((route, decision, plain, white, ms, flag))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('log', type=Path)
    parser.add_argument('samples', type=int)
    args = parser.parse_args()
    for row in paired(args.log, args.samples):
        print(*row)
