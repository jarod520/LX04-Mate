"""Offline competing final-phone probe. No activation or network connection."""
import argparse
import csv
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np
import sherpa_onnx as so

MODES = {
    'target': ['zh ì'],
    'chen': ['zh ì','ch én'],
    'phones': ['zh ì','ch én','zh ū','zh ù sh ǒu','z i','ài'],
    'tones': ['zh ì','ch én','zh ū','zh ù','zh ǐ','zh í','z i','ài','zh ù sh ǒu'],
}


def classify(detector, samples):
    stream = detector.create_stream()
    for offset in range(0, len(samples), 1280):
        stream.accept_waveform(16000, samples[offset:offset+1280])
        while detector.is_ready(stream):
            detector.decode_stream(stream)
            result = detector.get_result(stream)
            if result:
                return int(result)
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('models',type=Path)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('--mode', choices=MODES, default='target')
    args = parser.parse_args()
    models = {key:str(next(args.models.glob(key+'-epoch-13-*64'+
              ('.onnx' if key=='decoder' else '.int8.onnx'))))
              for key in ['encoder','decoder','joiner']}
    counts = Counter()
    with tempfile.TemporaryDirectory() as tmp:
        kw = Path(tmp)/'keywords.txt'
        kw.write_text(''.join(f'n ǐ h ǎo x iǎo {phone} @{i}\n'
                              for i,phone in enumerate(MODES[args.mode],1)),encoding='utf8')
        detector = so.KeywordSpotter(**models, tokens=str(args.models/'tokens.txt'),
            keywords_file=str(kw), num_threads=1, keywords_score=4,
            keywords_threshold=.02,max_active_paths=8)
        with args.manifest.open(encoding='utf-8-sig', newline='') as f:
            for row in csv.DictReader(f):
                if row['origin'] != 'synthetic' or row['label'] not in ('0','1'):
                    raise ValueError('expected labeled synthetic candidates')
                path = args.manifest.parent/row['file']
                if path.suffix == '.f32':
                    x = np.fromfile(path,'<f4')
                elif path.suffix in ('.s16','.s16le'):
                    x = np.fromfile(path,'<i2').astype('f')/32768
                else:
                    raise ValueError('expected mono 16 kHz raw PCM')
                end = int(row['end_sample'])
                if not 0 < end <= len(x) or not np.isfinite(x).all():
                    raise ValueError('invalid candidate')
                hit = classify(detector,x[max(0,end-28160):end+7680])
                counts[row['label'],hit] += 1
    for (label,hit),n in sorted(counts.items()):
        print(label, MODES[args.mode][hit-1] if hit else 'no hit', n)


if __name__ == '__main__':
    main()
