"""Validate one isolated background-head replay before comparing scores."""
import argparse
import json
import math
from pathlib import Path
import re


def check(path,samples):
    rows=[]
    reviews=[]
    counts=[]
    ends=[]
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if line.startswith('[bg25]'):
            m=re.fullmatch(r'\[bg25\] route=(-?\d+) score=(\S+) ms=(\S+)',line)
            if not m:
                raise ValueError('bad observation')
            route,score,elapsed=int(m[1]),float(m[2]),float(m[3])
            if not math.isfinite(score) or not math.isfinite(elapsed) or elapsed<0:
                raise ValueError('invalid measurement')
            rows.append((route,score,elapsed))
        elif line.startswith('[bg25-input]'):
            ends.append(line)
        elif line.startswith('[lat] {'):
            item=json.loads(line[6:])
            if item['stage']=='kws_gate':
                reviews.append(item)
            elif item['stage']=='kws_gate_summary':
                counts.append((item['reviews'],item['accepted']))
    if samples<=0 or ends!=[f'[bg25-input] bytes={2*samples} eof=1']:
        raise ValueError('incomplete gate input')
    if not rows or len(rows)!=len(reviews) or counts!=[(len(rows),sum(
            item['decision']=='accept' for item in reviews))]:
        raise ValueError('review count mismatch')
    out=[]
    for (route,score,elapsed),item in zip(rows,reviews):
        if item['route']!=route or item.get('dual',0):
            raise ValueError('expected single review on matching route')
        out.append((item['fed_ms'],route,item['decision'],score,elapsed))
    return out


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('log',type=Path)
    p.add_argument('samples',type=int)
    args=p.parse_args()
    for row in check(args.log,args.samples):
        print(*row)
