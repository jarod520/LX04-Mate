"""Offline forced alignment of competing wake phrases on the streaming encoder."""
import ctypes as C
from pathlib import Path
import numpy as np
import onnxruntime as ort


class PhoneProbe:
    def __init__(self, root, library):
        root = Path(root)
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        def load(key):
            return ort.InferenceSession(str(next(root.glob(key+'-epoch-13-*.onnx'))),
                                        options, providers=['CPUExecutionProvider'])
        self.encoder, self.decoder, self.joiner = map(load, ['encoder','decoder','joiner'])
        self.fb = C.CDLL(str(Path(library).resolve())).fbank_extract
        self.fb.argtypes = [C.c_void_p, C.c_int, C.c_void_p, C.POINTER(C.c_int)]
        tokens = dict(line.split() for line in (root/'tokens.txt').read_text('utf8').splitlines())
        self.phrases = []
        contexts = []
        for final in ['zh ì','ch én','zh ū','zh ù','z i','ài','zh ǐ','zh í']:
            seq = [int(tokens[p]) for p in ('n ǐ h ǎo x iǎo '+final).split()]
            ctx = []
            rolling = [-1,0]
            for token in seq:
                pair = tuple(rolling[-2:])
                if pair not in contexts:
                    contexts.append(pair)
                ctx.append(contexts.index(pair))
                rolling.append(token)
            self.phrases.append((seq,ctx))
        self.dec = self.decoder.run(None, {'y':np.asarray(contexts,np.int64)})[0]

    def encode(self, audio):
        x = np.ascontiguousarray(np.clip(audio*32768,-32768,32767), dtype='<i2')
        f = np.empty(((len(x)+80)//160,80), np.float32)
        n = C.c_int()
        if self.fb(x.ctypes.data,len(x),f.ctypes.data,C.byref(n)) or n.value != len(f):
            raise ValueError('fbank')
        state = [np.zeros([1 if k=='N' else k for k in i.shape],
                          np.int64 if i.type=='tensor(int64)' else np.float32)
                 for i in self.encoder.get_inputs()[1:]]
        names = [i.name for i in self.encoder.get_inputs()]
        chunks = []
        for start in range(0,len(f)-44,32):
            outputs = self.encoder.run(None,dict(zip(names,[f[None,start:start+45]]+state)))
            chunks.append(outputs[0][0])
            state = outputs[1:]
        return np.concatenate(chunks)

    def posteriors(self, enc):
        logits = self.joiner.run(None, dict(encoder_out=np.repeat(enc,len(self.dec),axis=0),
                                           decoder_out=np.tile(self.dec,(len(enc),1))))[0]
        logits -= logits.max(1,keepdims=True)
        logits -= np.log(np.exp(logits).sum(1,keepdims=True))
        return logits.reshape(len(enc),len(self.dec),-1)

    def score(self, enc):
        logp = self.posteriors(enc)
        scores = []
        for seq,ctx in self.phrases:
            # Free start/end. Blank or one label per encoder step.
            dp = np.full(len(seq)+1,-np.inf)
            dp[0] = 0
            for frame in logp:
                emit = dp[:-1] + frame[ctx,seq]
                dp[1:-1] += frame[ctx[1:],0]
                dp[1:] = np.maximum(dp[1:],emit)
            scores.append(dp[-1])
        return np.array(scores)


def main():
    import argparse
    import csv
    parser = argparse.ArgumentParser()
    parser.add_argument('models')
    parser.add_argument('fbank')
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--windows', type=Path, help='new synthetic benchmark file')
    args = parser.parse_args()
    probe = PhoneProbe(args.models, args.fbank)
    from contextlib import ExitStack
    with ExitStack() as stack:
        f = stack.enter_context(args.manifest.open(encoding='utf-8-sig',newline=''))
        dest = stack.enter_context(args.windows.open('xb')) if args.windows else None
        rows = csv.DictReader(f)
        print('index,label,target,margin_chen')
        for i,row in enumerate(rows):
            if row['origin'] != 'synthetic' or row['label'] not in ('0','1'):
                raise ValueError('synthetic fixtures only')
            path = args.manifest.parent/row['file']
            if path.suffix == '.f32':
                x = np.fromfile(path,'<f4')
            elif path.suffix in ('.s16','.s16le'):
                x = np.fromfile(path,'<i2').astype('f')/32768
            else:
                raise ValueError('expected raw mono 16 kHz samples')
            end = int(row['end_sample'])
            if not 0 < end <= len(x) or not np.isfinite(x).all():
                raise ValueError('invalid audio or anchor')
            clip = np.pad(x,(29760,3200))[end:end+32960]
            if dest:
                np.clip(clip*32768,-32768,32767).astype('<i2').tofile(dest)
            result = probe.score(probe.encode(clip))
            print(i,row['label'],result[0],result[0]-result[1],sep=',')


if __name__ == '__main__':
    main()
