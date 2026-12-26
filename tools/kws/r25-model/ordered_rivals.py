"""Speaker-held-out development check. Compare competing ordered sequences."""
import argparse
from pathlib import Path

import numpy as np

from ordered25 import score, tensor, unit


def classify(train, test):
    center=tensor(train['x']).mean(axis=(0,1))
    scores=[]
    for word in ('target','zhi3','zhu1'):
        index=(train['phrase']==word)&(train['condition']=='quiet')
        if not index.any() or not np.all(train['origin'][index]=='synthetic'):
            raise ValueError('missing or non-synthetic reference set')
        bins=(train['x'][index,-24:]-center).reshape(index.sum(),8,3,128).mean(axis=2)
        # The rival probe uses a shorter 25-frame search window.
        scores.append(score((center,unit(bins)),test,frames=25))
    return np.stack(scores,axis=1)


def evaluate(train,views):
    if not views:
        raise ValueError('at least one evaluation view is required')
    first=views[0]
    if not set(first['phrase'])=={'target','zhi3','zhu1'}:
        raise ValueError('explicit phrase labels required')
    if len(set(first['id']))!=len(first['id']):
        raise ValueError('duplicate evaluation id')
    for view in views:
        for key in ('id','group','phrase'):
            if not np.array_equal(first[key],view[key]):
                raise ValueError('view alignment mismatch')
    out=np.empty((len(views),len(first['id']),3))
    for group in np.unique(first['group']):
        keep=train['group']!=group
        test=first['group']==group
        if not np.any(~keep):
            raise ValueError('missing shared speaker key')
        fold={k:train[k][keep] for k in ('x','condition','phrase','origin')}
        x=np.concatenate([v['x'][test] for v in views])
        out[:,test]=classify(fold,x).reshape(len(views),-1,3)
    return out


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('train',type=Path)
    p.add_argument('views',nargs='+',type=Path)
    args=p.parse_args()
    def load(path):
        with np.load(path,allow_pickle=False) as d:
            return dict(d)
    views=[load(f) for f in args.views]
    scores=evaluate(load(args.train),views)
    for index,threshold in [(1,-.0856),(2,-.05)]:
        blocked=scores[:,:,0]-scores[:,:,index]<threshold
        for label in ('target','zhi3','zhu1'):
            select=views[0]['phrase']==label
            print('rival',index,label,'total',select.sum(),'blocked',blocked[:,select].sum(1))
