from pathlib import Path
import argparse
import csv
import numpy as np
from background25 import fit,predict
from extract_features import pcm,encoder


def sweep(extract,model,signal,anchor):
    ends=[anchor+offset for offset in (0,1280,2560)]
    if anchor<28160 or ends[-1]>len(signal):
        raise ValueError('need full history and 160 ms of post-roll')
    return predict(model,np.stack([extract(signal,end) for end in ends]))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Offline context sensitivity, not three independent trials')
    for key in ('training','manifest','dll','encoder'):
        parser.add_argument(key,type=Path)
    args=parser.parse_args()
    with np.load(args.training,allow_pickle=False) as d:
        model=fit(d['x'],d['label'].astype(int),d['origin'])
    extract=encoder(args.dll,args.encoder)
    print('index,fed,plus80,plus160')
    with args.manifest.open(encoding='utf-8-sig',newline='') as f:
        for i,row in enumerate(csv.DictReader(f)):
            signal=pcm(args.manifest.parent/row['file'])
            scores=sweep(extract,model,signal,int(row['end_sample']))
            print(i,*scores,sep=',')
