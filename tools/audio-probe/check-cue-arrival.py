"""Estimate cue arrival at the LX04 microphones from the cached waveform."""
from pathlib import Path
import json
import re
import sys
import wave

import numpy as np


def correlate(capture, reference):
    length = len(capture) + len(reference) - 1
    nfft = 1 << length.bit_length()
    coeff = np.fft.irfft(
        np.fft.rfft(capture, nfft) * np.fft.rfft(reference[::-1], nfft), nfft
    )[len(reference)-1:len(capture)]
    sums = np.cumsum(np.r_[0., capture**2])
    denom = np.sqrt(np.maximum(1, sums[len(reference):] - sums[:-len(reference)]))
    return coeff[:len(denom)] / denom / np.linalg.norm(reference)


def main():
    base = Path(sys.argv[1])
    lines = base.with_suffix(".log").read_text(encoding="utf-8-sig").splitlines()
    events = next(json.loads(line) for line in lines if line.startswith('[{"kind"'))
    wire = next(json.loads(line) for line in lines if line.startswith('{"hardwarePlayback"'))
    start = int(next(line for line in lines if re.fullmatch(r"\d{13}", line)))
    wake = next(row["ts_ms"] for row in events if row["kind"] == "keyword_wake")
    raw = np.fromfile(base.with_suffix(".pcm"), dtype="<i2").reshape(-1, 3)
    with wave.open(str(base) + "-cue.wav", "rb") as wav:
        assert wav.getsampwidth() == 2
        rate = wav.getframerate()
        cue = np.frombuffer(wav.readframes(wav.getnframes()), "<i2").reshape(-1,wav.getnchannels()).mean(1)
    if rate != 16000:
        cue = np.interp(np.arange(round(len(cue) * 16000 / rate)) * rate / 16000,
                        np.arange(len(cue)), cue)
    active = np.flatnonzero(np.abs(cue) > 200)
    offset = int(active[0])
    reference = np.diff(cue[offset:min(offset + 10000, int(active[-1]))])
    lo, hi = int((wake - start - 200) * 16), int((wake - start + 6500) * 16)
    for channel, track in enumerate(raw.T):
        scores = correlate(np.diff(track.astype(np.float64)), reference)
        segment = np.abs(scores[max(0, lo):min(hi, len(scores))])
        first = max(0, lo) + int(segment.argmax())
        print("channel", channel, "rough_arrival_ms_after_wake", round(start + first / 16 - wake, 1),
              "correlation", round(float(segment.max()), 3))
    frames = wire["hardwarePlayback"]
    if len(frames) >= 4:
        print("first task", [(r.get("stage", r["type"]), r["ts"] - wake, r.get("detail"))
                             for r in frames[:4]])


if __name__ == "__main__":
    main()
