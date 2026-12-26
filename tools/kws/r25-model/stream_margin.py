"""Offline relative label evidence for the verified epoch-13 Mandarin token IDs."""
import argparse
from hashlib import sha256
from pathlib import Path

import numpy as np
import onnx
from phone_probe import PhoneProbe


def parameters(root, library):
    root = Path(root)
    expected = {
        'encoder':'408bbd740838c42d5bf6d1c5b80b3c88b616c7860b92d980328b5b068c76ae48',
        'decoder':'63a22dd60f40fff082ac3e09afa507f6787da36df76ded2fbe145fa233e22c21',
        'joiner':'190d4067b4cc20b72a42a1916e69d92052000fb7051a427ebb1bc72a69207dc1',
    }
    for key, digest in expected.items():
        files = list(root.glob(key+'-epoch-13-*.onnx'))
        if len(files)!=1 or sha256(files[0].read_bytes()).hexdigest()!=digest:
            raise ValueError('unexpected model: '+key)
    probe = PhoneProbe(root,library)
    labels = [131,250,88,249,179,124,182,203,79,200]
    if probe.phrases[0][0]!=labels[:8] or probe.phrases[1][0]!=labels[:6]+labels[8:]:
        raise ValueError('wrong token mapping')
    graph = onnx.load(str(next(root.glob('joiner-epoch-13-*.onnx')))).graph
    params = {v.name.split('.')[-1]:onnx.numpy_helper.to_array(v) for v in graph.initializer}
    w = (params['weight_quantized'].astype('f')-params['weight_zero_point'])*params['weight_scale']
    bias = params['bias']
    context = probe.phrases[0][1]+probe.phrases[1][1][-2:]
    return probe.dec[context],(w[:,labels]-w[:,:1]).T,bias[labels]-bias[0]


def project(params, x):
    c,w,b = params
    x = np.asarray(x,dtype=np.float32)
    if x.shape[-1]!=320 or not np.isfinite(x).all():
        raise ValueError('invalid encoder features')
    flat = x.reshape(-1,320)
    values = [np.tanh(flat+ci)@wi+bi for ci,wi,bi in zip(c,w,b)]
    return np.stack(values,axis=-1).reshape(*x.shape[:-1],10)


def score(z):
    if z.ndim!=3 or z.shape[1:]!=(48,10) or not np.isfinite(z).all():
        raise ValueError('expected 48 by 10 relative logits')
    def path(q):
        dp = np.full((len(q),9),-np.inf)
        dp[:,0] = 0
        for j in range(q.shape[1]):
            dp[:,1:] = np.maximum(dp[:,1:],dp[:,:-1]+q[:,j])
        return dp[:,-1]
    a = path(z[:,:,:8])
    b = path(z[:,:,[0,1,2,3,4,5,8,9]])
    return np.column_stack([a,a-b])


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('models')
    parser.add_argument('fbank')
    parser.add_argument('export',type=Path)
    parser.add_argument('--views',type=Path)
    args = parser.parse_args()
    params = parameters(args.models,args.fbank)
    with args.export.open('xb') as f:
        f.write(b'LX25MAR1')
        for item in params:
            f.write(item.astype('<f4').tobytes())
    if args.views:
        with np.load(args.views,allow_pickle=False) as d:
            z = project(params,d['x'])
        print('index,early,early_margin,late,late_margin')
        for i,(early,late) in enumerate(zip(score(z[:,:48]),score(z[:,8:]))):
            print(i,*early,*late,sep=',')
