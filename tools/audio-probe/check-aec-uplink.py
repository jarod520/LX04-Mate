"""Measure the cached cue in the raw microphones and gateway mono uplink."""
import base64
import json
from pathlib import Path
import re
import runpy
import sys
import wave

import numpy as np

ROOT = Path(__file__).parent
correlate = runpy.run_path(str(ROOT / "check-cue-arrival.py"))["correlate"]
RATE = 16000


def rms(track):
    return float(np.sqrt(np.mean(np.square(track, dtype=np.float64))))


def details(track, epoch, wake, reference):
    first = max(0, round((wake + 450 - epoch) * RATE / 1000))
    last = min(len(track) - len(reference), round((wake + 1500 - epoch) * RATE / 1000))
    if last <= first:
        return None
    data = track[first:last + len(reference)].astype(np.float64)
    scores = np.abs(correlate(np.diff(data), reference))
    offset = int(scores.argmax())
    basestart = max(0, round((wake - 1000 - epoch) * RATE / 1000))
    baseline_end = max(0, round((wake - 150 - epoch) * RATE / 1000))
    prompt_begin = max(0, round((wake + 850 - epoch) * RATE / 1000))
    prompt_end = min(len(track), round((wake + 1800 - epoch) * RATE / 1000))
    fit = data[offset:offset + len(reference) + 1]
    dry = rms(track[basestart:baseline_end])
    wet = rms(track[prompt_begin:prompt_end])
    return {"peak_rho": round(float(scores[offset]), 4),
            "fitted_echo_diff_rms": round(float(scores[offset] * rms(np.diff(fit))), 3),
            "pre_cue_rms": round(dry, 3), "during_cue_rms": round(wet, 3),
            "cue_window_delta_db": round(float(20 * np.log10(max(wet, 0.001) / max(dry, 0.001))), 1)}


def main(base):
    lines = base.with_suffix(".log").read_text(encoding="utf-8-sig").splitlines()
    events = next(json.loads(line) for line in lines if line.startswith('[{"kind"'))
    capture_epoch = int(next(line for line in lines if re.fullmatch(r"\d{13}", line)))
    wake = next(row["ts_ms"] for row in events if row["kind"] == "keyword_wake")
    raw = np.fromfile(base.with_suffix(".pcm"), dtype="<i2").reshape(-1, 3)
    with wave.open(str(base) + "-cue.wav", "rb") as wav:
        assert wav.getsampwidth() == 2 and wav.getframerate() == RATE
        cue = np.frombuffer(wav.readframes(wav.getnframes()), "<i2").reshape(-1, wav.getnchannels()).mean(1)
    active = np.flatnonzero(np.abs(cue) > 200)
    start = int(active[0])
    reference = np.diff(cue[start:min(start + 10000, int(active[-1]))])
    for index in range(3):
        print(f"raw{index}", details(raw[:, index], capture_epoch, wake, reference))
    rows = [json.loads(line) for line in Path(str(base) + "-uplink.ndjson").read_text().splitlines()
            if line.strip()]
    if not rows:
        raise ValueError("Gateway produced no live uplink frames")
    assert all(r["channels"] == 1 and r["sample_rate"] == RATE for r in rows)
    chunks = [np.frombuffer(base64.b64decode(r["pcm_b64"]), "<i2") for r in rows]
    gaps = sum((b["ts"] - a["ts"]) > max(40, len(c) / RATE * 1750)
               for a, b, c in zip(rows, rows[1:], chunks))
    waveforms = np.concatenate(chunks)
    # The timestamp is taken after reading each block. Use median clock offset.
    block_end_ms = np.cumsum([len(c) for c in chunks]) / 16
    stamps = np.array([r["ts"] for r in rows])
    offset = float(np.median(stamps - block_end_ms))
    print("uplink", len(rows), len(waveforms), "gaps", gaps,
          "clock_error_p95_ms", round(float(np.quantile(np.abs(stamps - block_end_ms - offset), 0.95)), 2),
          details(waveforms, offset, wake, reference))


    tracks = Path(str(base) + "-tracks")
    if tracks.exists():
        paired = [np.fromfile(tracks / f"{name}.pcm", dtype="<i2") for name in ("pre", "post", "ref")]
        assert len({len(data) for data in paired}) == 1
        timeline = [line.split(",") for line in (tracks / "uplink.csv").read_text().splitlines()]
        paired_epoch = float(np.median([int(row[2]) - (int(row[0]) + len(chunks[0])) / 16
                                       for row in timeline]))
        for name, track in zip(("pre", "post", "ref"), paired):
            print(f"paired {name}", details(track, paired_epoch, wake, reference))
        pre, post, ref = paired
        for start_ms, end_ms in ((850, 1100), (1100, 1500), (850, 1800)):
            lo = round((wake + start_ms - paired_epoch) * 16)
            hi = round((wake + end_ms - paired_epoch) * 16)
            pre_rms, post_rms, ref_rms = (rms(track[lo:hi]) for track in paired)
            print(f"paired {start_ms}–{end_ms} ms", round(pre_rms, 3), round(post_rms, 3),
                  round(ref_rms, 3), "pre/post dB", round(20 * np.log10(pre_rms / post_rms), 2))


if __name__ == "__main__":
    for name in sys.argv[1:]:
        print(name)
        main(Path(name))
