"""Write the offline lab prefix and PCM to a binary pipe, without disk staging."""
import argparse
import sys
import numpy as np
from background25 import fit


def prefix(path):
    with np.load(path,allow_pickle=False) as d:
        model=fit(d['x'],d['label'].astype(int),d['origin'])
    params=np.asarray(model,dtype='<f4')
    if params.shape!=(3,1920) or not np.isfinite(params).all():
        raise ValueError('invalid parameters')
    return b'BG25LAB1'+params.tobytes()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('training')
    args=parser.parse_args()
    if sys.stdout.isatty() or sys.stdin.isatty():
        parser.error('binary pipes required')
    params=prefix(args.training)
    pcm=sys.stdin.buffer.read()
    if not pcm or len(pcm)%2:
        parser.error('expected complete PCM16 samples')
    sys.stdout.buffer.write(params+pcm)
