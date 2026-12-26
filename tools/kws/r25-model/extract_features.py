"""Offline extraction. Label and align outside the model, never infer positives from VAD."""
import argparse, ctypes as C, csv, wave
from pathlib import Path
import numpy as np
import onnxruntime as ort


def pcm(path):
    if path.suffix.lower() == '.wav':
        with wave.open(str(path)) as f:
            if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, 16000):
                raise ValueError('expected 16 kHz mono PCM16')
            return np.frombuffer(f.readframes(f.getnframes()), '<i2')
    if path.suffix.lower() not in ('.s16', '.s16le') or path.stat().st_size % 2:
        raise ValueError('expected mono s16 or wav')
    return np.fromfile(path, '<i2')


def filterbank(lib):
    fb = C.CDLL(str(lib.resolve())).fbank_extract
    fb.argtypes = [C.c_void_p, C.c_int, C.c_void_p, C.POINTER(C.c_int)]
    def extract(signal, end):
        if not 0 < end <= len(signal):
            raise ValueError('anchor outside signal')
        x = signal[max(0, end-28160):end].astype(float)
        x = np.pad(x, (28160-len(x), 0))
        rms = np.sqrt(np.mean(x*x))
        gain = min(10, 819.2/max(rms, 1e-6), 28000/max(1, abs(x).max()))
        x = (x*max(1, gain)).astype('<i2')
        f = np.empty((1, 176, 80), np.float32)
        n = C.c_int()
        if fb(x.ctypes.data, len(x), f.ctypes.data, C.byref(n)) or n.value != 176:
            raise RuntimeError('invalid filterbank output')
        return f
    return extract


def encoder(lib, model):
    fb = filterbank(lib)
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = opt.inter_op_num_threads = 1
    opt.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
    session = ort.InferenceSession(str(model), opt, providers=['CPUExecutionProvider'])

    def extract(signal, end):
        f = fb(signal, end)
        a, lengths = session.run(None, dict(x=f, x_lens=np.array([176], np.int64)))
        z = a[0, :int(lengths[0])]
        if z.shape != (42, 128) or not np.isfinite(z).all():
            raise ValueError('unexpected encoder output')
        return z
    return extract


def main():
    p = argparse.ArgumentParser()
    for key in ('manifest', 'lib', 'model', 'output'):
        p.add_argument(key, type=Path)
    args = p.parse_args()
    extract = encoder(args.lib, args.model)
    with args.manifest.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    data = {k: np.array([r[k].strip() for r in rows])
            for k in ('id', 'group', 'origin', 'label', 'condition')}
    if not rows or len(set(data['id'])) != len(rows) or any('' in v for v in data.values()):
        raise ValueError('empty fields or duplicate sample ID')
    if not set(data['origin']) <= {'human', 'synthetic', 'background'} or not set(data['label']) <= {'0','1'}:
        raise ValueError('invalid origin/label')
    if any(r['origin'].strip() == 'background' and int(r['label']) for r in rows):
        raise ValueError('positive background')
    x = [extract(pcm(args.manifest.parent/r['file']), int(r['end_sample'])) for r in rows]
    np.savez_compressed(args.output, x=np.stack(x), **data)


if __name__ == '__main__':
    main()
