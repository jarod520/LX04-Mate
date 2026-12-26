"""Locate possible wake19 anchors using just the saved PCM and rounded gate logs."""
import argparse
import ctypes as C
from pathlib import Path

import numpy as np


def matches(audio, rms, peak, library, stride=1, phase=0):
    if stride <= 0 or not 0 <= phase < stride:
        raise ValueError('invalid sample grid')
    if audio.dtype != np.dtype('<i2') or audio.ndim != 1 or not audio.flags.c_contiguous:
        raise ValueError('contiguous raw mono s16 expected')
    if len(audio)<28200:
        return
    total = np.cumsum(np.r_[0., (audio.astype(float)/32768)**2])
    energy = np.sqrt((total[28160:]-total[:-28160])/28160)
    ends = np.flatnonzero(np.abs(energy-rms) <= .000005001)+28160
    ends = ends[(ends >= 28200) & (ends % stride == phase) & (ends+40 <= len(audio))]
    lib = C.CDLL(str(library.resolve()))
    lib.step13.argtypes = [C.c_void_p, C.c_int]
    lib.step13.restype = C.c_float
    value = C.c_float.in_dll(lib, 'logit19')
    for end in ends:
        # 22 hops replace the entire 88-frame history before scoring.
        for j in range(21, -1, -1):
            start = int(end)-1280*j-1320
            lib.step13(audio.ctypes.data + 2*start,int(j==0))
        if abs(value.value-peak)<=.005001:
            yield int(end), energy[end-28160], value.value


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('library',type=Path)
    parser.add_argument('clip',type=Path)
    parser.add_argument('rms',type=float)
    parser.add_argument('peak',type=float)
    parser.add_argument('--stride',type=int,default=1)
    parser.add_argument('--phase',type=int,default=0)
    args=parser.parse_args()
    if args.clip.stat().st_size % 2: raise ValueError('partial sample')
    x=np.fromfile(args.clip,'<i2')
    found=list(matches(x,args.rms,args.peak,args.library,args.stride,args.phase))
    print('matched',len(found))
    for end,rms,peak in found[:20]:
        print(end, f'{end/16:.4f} ms', f'rms={rms:.8f}', f'peak={peak:.6f}')
    if len(found)!=1:
        raise SystemExit('unresolved or ambiguous, verify against other scores')
