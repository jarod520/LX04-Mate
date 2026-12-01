"""Mix a wake phrase and a near-homophone into a three-channel LX04 TV recording."""

import argparse
import json
from pathlib import Path

import numpy as np


RATE = 16000
WINDOW = 3 * RATE
LEVELS = (12, 6, 0, -6, 6, 0, -6, 12, 6, 0, None, None, 6, 0)


def read_pcm(path, channels):
    pcm = np.fromfile(path, '<i2')
    if not pcm.size or pcm.size % channels or path.stat().st_size != pcm.size * 2:
        raise ValueError(f'invalid {channels}-channel PCM16 input: {path}')
    return pcm.astype(np.float64).reshape(-1, channels)


def trim_speech(signal):
    active = np.flatnonzero(np.abs(signal) > np.max(np.abs(signal)) * 0.015)
    if not active.size:
        raise ValueError('silent speech input')
    return signal[active[0]:active[-1] + 1]


def write_pcm(path, samples):
    rounded = np.rint(samples)
    if rounded.min() < -32768 or rounded.max() > 32767:
        raise ValueError(f'mixture clips: {path}')
    rounded.astype('<i2').tofile(path)


def rms(samples):
    return np.sqrt(np.mean(np.square(samples)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tv', type=Path, help='16 kHz PCM16 with two microphones and a playback reference')
    parser.add_argument('destination', type=Path, help='new directory for recording, comparison and timestamps')
    parser.add_argument('--wake', type=Path, nargs=2, required=True, help='two mono 16 kHz PCM16 wake recordings')
    parser.add_argument('--near', type=Path, nargs=2, required=True, help='two mono 16 kHz PCM16 near-homophones')
    parser.add_argument('--seed', type=int, default=988151)
    args = parser.parse_args()

    tv = read_pcm(args.tv, 3)
    if len(tv) <= WINDOW:
        parser.error('need more than three seconds of TV')
    wakes = [trim_speech(read_pcm(path, 1)[:, 0]) for path in args.wake]
    negatives = [trim_speech(read_pcm(path, 1)[:, 0]) for path in args.near]
    rng = np.random.default_rng(args.seed)
    segments, trials = [], []
    for index, snr in enumerate(LEVELS):
        offset = int(rng.integers(len(tv) - WINDOW))
        segment = tv[offset:offset + WINDOW].copy()
        start = 13500 + int(rng.integers(1500))
        end = start
        kind = 'tv'
        if snr is not None:
            kind = 'wake' if index < 10 else 'near'
            phrase = (wakes if kind == 'wake' else negatives)[index % 2]
            end = start + len(phrase)
            if end >= WINDOW:
                parser.error('speech exceeds its three-second window')
            noise_rms = rms(segment[start:end, :2])
            if not noise_rms:
                parser.error('silent TV under speech')
            # One-sample offset and a modest level difference on the second microphone.
            # Channel 2 is the device playback reference and is copied verbatim.
            gain = noise_rms / rms(phrase) * 10 ** (snr / 20) / rms(np.array([1, .92]))
            segment[start:end, 0] += gain * phrase
            segment[start + 1:end + 1, 1] += .92 * gain * phrase
        segments.append(segment)
        trials.append(dict(kind=kind, snr_db=snr, background_start_sample=offset,
                           start_sample=index * WINDOW + start, end_sample=index * WINDOW + end))

    samples = np.concatenate(segments)
    args.destination.mkdir()
    write_pcm(args.destination / 'record.pcm', samples)
    write_pcm(args.destination / 'mean.pcm', samples[:, :2].mean(axis=1))
    text = json.dumps(dict(rate=RATE, window_samples=WINDOW, trials=trials), indent=2)
    (args.destination / 'trials.json').write_text(text + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
