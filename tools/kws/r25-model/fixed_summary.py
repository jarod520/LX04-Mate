"""Paired summary. Never report timings for an incomplete parity run."""
import argparse
import math
from pathlib import Path
from statistics import median


def parse(path):
    lines=path.read_text(encoding='utf-8-sig').splitlines()
    if len(lines)!=27 or lines[-1]!='exact 12':
        raise ValueError('expected complete 12-pair parity confirmation')
    loads=[]
    pairs=[]
    for i in (0,1):
        tag,index,ms=lines[i].split()
        if tag!='load' or int(index)!=i or not 0<float(ms)<math.inf:
            raise ValueError('invalid load time')
        loads.append(float(ms))
    for row in range(12):
        pair={}
        for j in (0,1):
            tag,index,variant,wall,cpu=lines[2+row*2+j].split()
            if (tag!='run' or int(index)!=row or int(variant)!=(j^(row&1))
                    or not all(0<float(v)<math.inf for v in [wall,cpu])):
                raise ValueError('invalid paired timing')
            pair[int(variant)]=(float(wall),float(cpu))
        pairs.append(pair)
    return loads,pairs


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('log',type=Path)
    args=parser.parse_args()
    loads,pairs=parse(args.log)
    print('load_ms',*loads)
    for k,name in enumerate(['wall','thread_cpu']):
        a,b=zip(*[(p[0][k],p[1][k]) for p in pairs[2:]])
        print(name,'medians_ms',median(a),median(b),'paired_change_pct',
              round(100*median(y/x-1 for x,y in zip(a,b)),2),
              'faster',sum(y<x for x,y in zip(a,b)),len(a))
