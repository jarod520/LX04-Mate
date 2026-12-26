"""Check timing coverage of shadow scores without changing gate decisions."""
import argparse
import json
import math
import re
from pathlib import Path

OBS = re.compile(r'^\[shadow25\] fed=(\d+) original=([01]) tick=(\d+) (missing|target=(\S+) margin=(\S+))$')


def read(path, expected):
    rows=[]
    reviews=[]
    ends=[]
    inputs=[]
    summaries=[]
    scores={}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        if line.startswith('[shadow25-input]'):
            inputs.append(line)
        elif line.startswith('[shadow25-score]'):
            _,tick,target,margin=line.split()
            values=float(target),float(margin)
            if int(tick) in scores or not all(map(math.isfinite,values)):
                raise ValueError('invalid score stream')
            scores[int(tick)]=values
        elif line.startswith('[shadow25]'):
            match=OBS.fullmatch(line)
            if not match:
                raise ValueError('malformed observation')
            fed,accepted,tick=map(int,match.groups()[:3])
            values=None if match[4]=='missing' else tuple(map(float,match.groups()[4:]))
            if values is not None and not all(map(math.isfinite,values)):
                raise ValueError('nonfinite score')
            rows.append((fed,accepted,tick,values))
        elif line.startswith('[lat] {'):
            event=json.loads(line[6:])
            if event.get('stage')=='kws_gate':
                reviews.append(event)
            elif event.get('stage')=='kws_gate_summary':
                summaries.append((event['reviews'],event['accepted']))
        elif line.startswith('{"event":"exit"'):
            ends.append(json.loads(line)['fed_samples'])
    accepted=sum(r['decision']=='accept' for r in reviews)
    if (inputs!=[f'[shadow25-input] bytes={expected*2} eof=1'] or
            ends not in ([],[expected]) or summaries!=[(len(reviews),accepted)] or
            not reviews or len(rows)!=2*len(reviews)):
        raise ValueError('incomplete input or observations')
    for review,early,late in zip(reviews,rows[::2],rows[1::2]):
        fed,ok,tick,_=early
        if (early[:2]!=late[:2] or late[2]!=tick+320 or fed!=review['fed_ms'] or
                tick!=450+((fed-250)//320)*320 or ok!=(review['decision']=='accept')):
            raise ValueError('time or decision mismatch')
        for row in early,late:
            if row[-1] is not None and scores.get(row[2])!=row[-1]:
                raise ValueError('observation differs from received score')
        yield fed,review['route'],ok,early[-1],late[-1],scores.get(tick+320)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('log',type=Path)
    parser.add_argument('samples',type=int)
    args=parser.parse_args()
    data=list(read(args.log,args.samples))
    print('fed_ms route accepted early_at_decision late_at_decision late_received')
    for row in data:
        print(*row)
    accepted=[r for r in data if r[2]]
    print('reviews',len(data),'accepted',len(accepted),'late available',
          sum(r[4] is not None for r in accepted))
