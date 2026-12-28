"""Model development on paired synthetic speech and public background.
Source NPZs contain float mono 16 kHz clips normalized to unit RMS.
Use a local manifest. Do not include household speech in model fitting.
"""
import numpy as np


def norm(x):
    x = np.asarray(x, dtype=float)
    if x.ndim != 1 or not np.isfinite(x).all() or not len(x):
        raise ValueError('expected finite mono signal')
    level = np.sqrt(np.mean(x*x))
    if level < 1e-7:
        raise ValueError('silent source')
    return x/level


def mix(y, noise, rng, snr, lag):
    q = np.interp(np.arange(0,len(y),rng.uniform(.86,1.46)),np.arange(len(y)),y)
    for _ in range(3):
        k = rng.integers(90,1530)
        q[k:] += rng.uniform(-.2,.2)*q[:-k]
    q = norm(q)
    x = noise.copy()
    end = len(x)-lag
    a,b = max(end-len(q),0), min(end,len(x))
    if a >= b:
        raise ValueError('no overlap')
    x[a:b] += q[a-end+len(q):b-end+len(q)]*10**(snr/20)
    return x


def generate(targets, rivals, public, repeats=24, seed=272601):
    """27 (group, audio) synthetic calls, comparable rivals, 48 background files.
    Groups 4,5,8 and background indices 32..47 are reserved for development checks.
    Alternating near words within each SNR stratum keeps the pairing balanced.
    """
    if len(public)!=48 or {g for g,_ in targets}!=set(range(9)):
        raise ValueError('unexpected source groups')
    rng = np.random.default_rng(seed)
    for rep in range(repeats):
        for k,(g,y) in enumerate(targets):
            held = g in (4,5,8)
            j = int(rng.integers(32,48) if held else rng.integers(32))
            noise = public[j]
            start = rng.integers(0,len(noise)-28160+1)
            n = norm(noise[start:start+28160]) + rng.normal(0,.02,28160)
            lag = int(rng.integers(-1660,5060))
            snr = (-3,0,3,6,12,20)[rep%6]
            variants = [(1,mix(y,n,rng,snr,lag)),(0,n)]
            if (rep//6)%2==0:
                choices = [d for h,d in rivals if h==g]
                distract = choices[rng.integers(len(choices))]
                variants.append((2,mix(distract,n,rng,snr,lag)))
            gain = min(rng.uniform(180,780),30000/max(abs(x).max() for _,x in variants))
            for label,x in variants:
                yield (label,g,j,rep*len(targets)+k,lag,snr,int(held)),(x*gain).astype('<i2')


def features(x):
    if x.ndim!=3 or x.shape[1:]!=(42,128) or not np.isfinite(x).all():
        raise ValueError('expected finite verifier features')
    a = x[:,6:].astype(float).reshape(len(x),3,12,128)
    return np.concatenate([a.mean(2),a.max(2),a.std(2)],2).reshape(len(x),-1)


def fit(x, meta):
    if meta.shape!=(len(x),7) or not set(meta[:,0])<={0,1,2}:
        raise ValueError('invalid pair metadata')
    hold = meta[:,6].astype(bool)
    if not np.array_equal(np.isin(meta[:,1],[4,5,8]),hold) or not np.array_equal(meta[:,2]>=32,hold):
        raise ValueError('crossed split')
    # Rival words are diagnostics, not replacements for genuine no-call background.
    use = (~hold) & (meta[:,0]<2)
    m = meta[use]
    pairs = m[m[:,0]==1,1:]
    if not len(pairs) or not np.array_equal(pairs,m[m[:,0]==0,1:]) or len(np.unique(pairs[:,2]))!=len(pairs):
        raise ValueError('missing, duplicated or misaligned pair')
    f = features(x[use])
    center, scale = f.mean(0), f.std(0).clip(.001)
    z = normalize(f,center,scale)
    v = z[m[:,0]==1] - z[m[:,0]==0]
    # Both absolute labels and same-background contrasts enter the ridge objective.
    w = np.linalg.solve(z.T@z+v.T@v+np.eye(z.shape[1])*.5,
                        z.T@(2.*m[:,0]-1)+v.sum(0)*2.)
    return center,scale,w


def normalize(f,center,scale):
    z = (f-center)/scale
    return z/np.linalg.norm(z,axis=1,keepdims=True).clip(.001)


def predict(model,x):
    center,scale,w = model
    return normalize(features(x),center,scale)@w
