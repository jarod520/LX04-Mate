"""Offline temporal classifier on frozen R25 encoder outputs."""
import numpy as np


def windows(x):
    # Two-frame average, then four adjacent bins, stride two frames.
    x = x[:, -32:].astype(np.float32).reshape(-1, 16, 2, 128).mean(2)
    return np.concatenate([x[:, j:j+13] for j in range(4)], 2)


def fit(x, y, seed=25, epochs=18):
    rng = np.random.default_rng(seed)
    x = windows(x)
    avg = x.mean((0, 1))
    scale = x.std((0, 1)).clip(.02)
    x = (x-avg)/scale
    y = y.astype(np.float32)
    if set(y) != {0, 1}:
        raise ValueError('both classes required')
    w = rng.normal(0, .028, (512, 32)).astype('f')
    b = np.zeros(32, 'f')
    a = rng.normal(0, .1, 32).astype('f')
    d = np.zeros(1, 'f')
    params = [w,b,a,d]
    first = [np.zeros_like(t) for t in params]
    second = [np.zeros_like(t) for t in params]
    step = 0
    for epoch in range(epochs):
        idx = rng.permutation(len(x))
        for i in range(0,len(idx),64):
            step += 1
            ids = idx[i:i+64]
            z = x[ids]
            h = z@w+b
            loc = h.argmax(1)
            pooled = h.max(1).clip(0)
            mask = (rng.random(pooled.shape) > .2).astype('f')/.8
            logits = (pooled*mask)@a+d
            err = (1/(1+np.exp(-logits.clip(-30,30)))-y[ids])
            err *= np.where(y[ids], .5/y.mean(), .5/(1-y.mean()))/len(ids)
            grad = np.zeros_like(h)
            grad[np.arange(len(ids))[:,None],loc,np.arange(32)] = (
                err[:,None]*a*mask*(pooled>0))
            grads = [z.reshape(-1,512).T@grad.reshape(-1,32)+.001*w,
                     grad.sum((0,1)),(pooled*mask).T@err,err.sum(keepdims=True)]
            for t,m,v,g in zip(params,first,second,grads):
                m *= .9
                m += .1*g
                v *= .999
                v += .001*g*g
                t -= .001*(m/(1-.9**step))/(np.sqrt(v/(1-.999**step))+1e-8)
    weights = w/scale[:,None]
    return weights,b-avg@weights,a,d


def predict(model,x):
    w,b,a,d = model
    return (windows(x)@w+b).max(1).clip(0)@a+d


def grouped(train, test, epochs=18):
    labels = train['label'].astype(int)
    groups = train['group']
    held = test['group']
    if len(held) == 0 or any(not str(g).strip() for g in [*groups,*held]):
        raise ValueError('missing group')
    if not set(train['origin']) <= {'synthetic','background'}:
        raise ValueError('this training experiment excludes human positives')
    if np.any((train['origin']=='background') & (labels==1)):
        raise ValueError('invalid positive background label')
    result = np.zeros(len(held))
    for group in np.unique(held):
        keep = groups != group
        select = held == group
        model = fit(train['x'][keep], labels[keep], epochs=epochs)
        result[select] = predict(model, test['x'][select])
    return result


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('training')
    parser.add_argument('evaluation')
    args = parser.parse_args()
    with np.load(args.training, allow_pickle=False) as training:
        train = dict(training)
    with np.load(args.evaluation, allow_pickle=False) as evaluation:
        test = dict(evaluation)
    scores = grouped(train, test)
    for origin in np.unique(test['origin']):
        for label in (0,1):
            mask = (test['origin']==origin) & (test['label'].astype(int)==label)
            print(origin, label, 'pass', int(sum(scores[mask]>=0)), '/', int(mask.sum()))
