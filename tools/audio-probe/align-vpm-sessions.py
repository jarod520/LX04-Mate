"""Find candidate offsets for 16 kHz S16LE VPM session dumps using NumPy."""

import argparse
from pathlib import Path
import numpy as np

RATE = 16000
HOP = 160
BANDS = (180, 310, 530, 900, 1500, 2500, 4200, 6750)


def features(signal):
    frames = np.lib.stride_tricks.sliding_window_view(signal, 320)[::HOP]
    power = abs(np.fft.rfft(frames * np.hanning(320))) ** 2
    frequencies = np.fft.rfftfreq(320, 1 / RATE)
    bands = [power[:, (frequencies >= lo) &
                     (frequencies < hi)].sum(axis=1)
             for lo, hi in zip(BANDS, BANDS[1:])]
    log_power = np.log1p(np.stack(bands, axis=1))
    return log_power[:, 1:] - log_power[:, :-1]


def scores(query, reference):
    query = query - query.mean(axis=0)
    windows = np.lib.stride_tricks.sliding_window_view(reference, len(query), axis=0).transpose(0, 2, 1)
    windows = windows - windows.mean(axis=1, keepdims=True)
    denominator = np.linalg.norm(query) * np.sqrt(np.sum(windows ** 2, axis=(1, 2)))
    return np.einsum('nfc,fc->n', windows, query) / np.maximum(denominator, 1e-9)


parser = argparse.ArgumentParser()
parser.add_argument('directory', type=Path, help='directory containing processed.pcm and data/session_*.pcm')
args = parser.parse_args()

def read_pcm(path):
    if path.stat().st_size < 640 or path.stat().st_size % 2:
        parser.error(f'{path}: expected at least 20 ms of 16 kHz S16LE audio')
    return np.fromfile(path, '<i2')


reference = features(read_pcm(args.directory / 'processed.pcm'))
print('file candidate_start_s score next_score_at_least_500ms_away')
for path in sorted((args.directory / 'data').glob('*.pcm')):
    query = features(read_pcm(path))
    if len(query) > len(reference):
        parser.error(f'{path}: session is longer than reference')
    if not np.any(query != query[:1]):
        print(path.name, 'no spectral variation')
        continue
    result = scores(query, reference)
    best = int(np.argmax(result))
    distinct = abs(np.arange(len(result)) - best) >= 50
    second = np.max(result[distinct]) if np.any(distinct) else float('nan')
    print(path.name, f'{best/100:.2f}', f'{result[best]:.3f}', f'{second:.3f}')
