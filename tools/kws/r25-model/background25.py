"""Offline target vs background baseline on the existing 42-frame verifier."""
import argparse
import numpy as np


def features(x):
    if x.ndim!=3 or x.shape[1:]!=(42,128) or not np.isfinite(x).all():
        raise ValueError('finite 42 x 128 inputs required')
    t=x[:,-30:].reshape(len(x),5,6,128)
    return np.concatenate([t.mean(2),t.max(2),t.std(2)],2).reshape(len(x),1920).astype(float)


def normalize(x,mean,std):
    z=(x-mean)/std
    return z/np.linalg.norm(z,axis=1,keepdims=True).clip(.001)


def fit(x,y,origin):
    # Never treat unlabeled field events or near words as background.
    mask=((origin=='synthetic')&(y==1))|((origin=='background')&(y==0))
    y=y[mask].astype(float)
    if set(y)!={0,1}:
        raise ValueError('both synthetic calls and labeled background required')
    t=features(x[mask])
    mean=t.mean(0)
    std=t.std(0).clip(.001)
    z=normalize(t,mean,std)
    w=z.T@np.linalg.solve(z@z.T+np.eye(len(y))*.25,2*y-1)
    return mean,std,w


def predict(model,x):
    mean,std,w=model
    return normalize(features(x),mean,std)@w


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('training')
    parser.add_argument('evaluation')
    args=parser.parse_args()
    with np.load(args.training,allow_pickle=False) as tr:
        model=fit(tr['x'],tr['label'].astype(int),tr['origin'])
    with np.load(args.evaluation,allow_pickle=False) as ev:
        scores=predict(model,ev['x'])
    print('index,score')
    for i,s in enumerate(scores):
        print(i,round(float(s),6),sep=',')
