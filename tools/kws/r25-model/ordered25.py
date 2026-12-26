"""Offline, speaker-independent ordered alignment on the verifier output."""
import argparse
from pathlib import Path

import numpy as np


def tensor(x):
    if x.ndim!=3 or x.shape[1:]!=(42,128) or not len(x) or not np.isfinite(x).all():
        raise ValueError('expected nonempty finite N x 42 x 128')
    return x.astype(np.float32,copy=False)


def unit(x):
    return x/np.maximum(np.linalg.norm(x,axis=-1,keepdims=True),1e-6)


def fit(base,augmentations):
    x=tensor(base['x'])
    origin=base['origin']
    if not set(origin)<= {'synthetic','background'} or len(origin)!=len(x):
        raise ValueError('no personal enrollment')
    positives=[x[(base['label'].astype(int)==1)&(origin=='synthetic')]]
    for extra in augmentations:
        if not np.all(extra['origin']=='synthetic'):
            raise ValueError('only synthetic augmentation accepted')
        positives.append(tensor(extra['x'])[extra['label'].astype(int)==1])
    center=x.mean(axis=(0,1))
    targets=np.concatenate(positives)[::8]
    if not len(targets):
        raise ValueError('no positive references')
    bins=(targets[:,-24:]-center).reshape(len(targets),8,3,128).mean(axis=2)
    return center,unit(bins)


def score(model,x,frames=36):
    if not 8<=frames<=42:
        raise ValueError('window must contain 8 to 42 frames')
    center,refs=model
    obs=unit(tensor(x)[:,-frames:]-center)
    results=[]
    for start in range(0,len(obs),32):
        block=obs[start:start+32]
        sim=(block.reshape(-1,128)@refs.reshape(-1,128).T).reshape(len(block),frames,len(refs),8)
        # Each reference bin must consume a distinct frame. Skips are free.
        dp=np.full((len(block),len(refs),9),-np.inf,np.float32)
        dp[:,:,0]=0
        for frame in range(frames):
            dp[:,:,1:]=np.maximum(dp[:,:,1:],dp[:,:,:-1]+sim[:,frame])
        results.extend(dp[:,:,-1].max(axis=1)/8)
    return np.asarray(results)


def prefix(model):
    center,refs=model
    if center.shape!=(128,) or refs.shape!=(68,8,128):
        raise ValueError('lab expects exactly 68 references')
    if not np.isfinite(center).all() or not np.isfinite(refs).all():
        raise ValueError('nonfinite weights')
    return b'LX25ORD1'+center.astype('<f4').tobytes()+refs.astype('<f4').tobytes()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('base',type=Path)
    parser.add_argument('evaluation',type=Path)
    parser.add_argument('--augment',nargs='*',type=Path,default=[])
    args=parser.parse_args()
    def load(path):
        with np.load(path,allow_pickle=False) as z:
            return dict(z)
    model=fit(load(args.base),[load(p) for p in args.augment])
    print('index,alignment')
    for i,value in enumerate(score(model,load(args.evaluation)['x'])):
        print(i,round(float(value),6),sep=',')
