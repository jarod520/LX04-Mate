"""Align LX04 microphone and OEM PCM tracks using two matching playback markers."""

import argparse
import json
from pathlib import Path

import numpy as np

RATE = 16000


def read_pcm(path):
    if path.stat().st_size % 2:
        raise ValueError(f"{path}: expected S16LE mono PCM")
    return np.fromfile(path, dtype="<i2").astype(float)


def match(signal, marker, center, radius):
    lower = max(0, round((center - radius) * RATE))
    upper = min(len(signal), round((center + radius) * RATE) + len(marker))
    excerpt = signal[lower:upper]
    if len(excerpt) < len(marker):
        raise ValueError("marker search lies outside the recording")
    corr = np.correlate(excerpt, marker, mode="valid")
    power = np.r_[0, np.cumsum(excerpt ** 2)]
    power = power[len(marker):] - power[:-len(marker)]
    score = np.abs(corr) / np.sqrt(np.maximum(power, 1) * np.dot(marker, marker))
    best = int(np.argmax(score))
    return lower + best, float(score[best])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mic", type=Path)
    parser.add_argument("oem", type=Path)
    parser.add_argument("marker", type=Path, help="16 kHz mono S16LE marker played twice")
    parser.add_argument("output", type=Path, help="new directory for marker-aligned PCM")
    parser.add_argument("--marker-times", nargs=2, type=float, required=True, help="approximate marker start times in microphone seconds")
    parser.add_argument("--radius", type=float, default=1.5, help="marker search radius in seconds")
    parser.add_argument("--min-correlation", type=float, default=0.25)
    parser.add_argument("--max-drift-ms", type=float, default=20)
    args = parser.parse_args()
    first, last = args.marker_times
    marker = read_pcm(args.marker)
    if not 0.05 * RATE <= len(marker) <= 0.5 * RATE or not np.any(marker):
        parser.error("need a non-silent marker lasting 50–500 ms")
    if not (0 < args.radius <= 3 and 0 < args.min_correlation <= 1 and
            args.max_drift_ms >= 0 and 0 <= first < last and last - first > 2 * args.radius):
        parser.error("invalid marker search parameters or overlapping search windows")

    tracks = (read_pcm(args.mic), read_pcm(args.oem))
    hits = [[match(track, marker, center, args.radius) for center in (first, last)] for track in tracks]
    for name, points in zip(("mic", "oem"), hits):
        print(f"{name}: " + ", ".join(f"{index / RATE:.4f}s r={score:.3f}" for index, score in points))
    if any(score < args.min_correlation for points in hits for _, score in points):
        parser.error("insufficient marker correlation")
    lengths = [points[1][0] - points[0][0] for points in hits]
    drift_ms = (lengths[1] - lengths[0]) * 1000 / RATE
    if abs(drift_ms) > args.max_drift_ms:
        parser.error(f"markers imply {drift_ms:.2f} ms drift or an incorrect match")
    length = min(lengths) - len(marker)
    if length <= 0:
        parser.error("empty interval between markers")
    args.output.mkdir()
    alignment = {
        "sample_rate": RATE,
        "samples": length,
        "marker_samples": len(marker),
        "drift_ms": drift_ms,
        "tracks": {},
    }
    for name, track, points in zip(("mic", "oem"), tracks, hits):
        start = points[0][0] + len(marker)
        track[start:start + length].astype("<i2").tofile(args.output / f"{name}.pcm")
        alignment["tracks"][name] = {
            "markers": [{"sample": index, "correlation": score} for index, score in points],
            "source_start_sample": start,
            "source_end_sample_exclusive": start + length,
        }
    (args.output / "alignment.json").write_text(json.dumps(alignment, indent=2) + "\n", encoding="utf-8")
    print(f"aligned samples={length} drift_ms={drift_ms:.2f}")


if __name__ == "__main__":
    main()
