#!/usr/bin/env python3
"""Compare diagnostic vectors on a manually labelled, presegmented replay."""

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import mean, pstdev


def average(vectors):
    return tuple(map(mean, zip(*vectors)))


def describe(slot, streams):
    left, right = slot["left_ms"], slot["right_ms"]
    if right == left:  # Select the central second for the TV-only controls.
        middle = (slot["start_ms"] + slot["end_ms"]) // 2
        left, right = middle - 500, middle + 500
    else:
        left -= 50
        right += 50
    descriptor = []
    for stream in (1, 2):
        bins = [[] for _ in range(3)]
        for time, vectors in sorted(streams[stream].items()):
            if left <= time < right:
                bins[(time - left) * 3 // (right - left)].append(average(vectors))
        if not all(bins):
            return None
        for vectors in bins:
            descriptor.extend(average(vectors))
    return descriptor


def evaluate(manifest, path):
    streams = {stream: defaultdict(list) for stream in (1, 2)}
    for line in path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        streams[record["stream"]][record["decoder_time_ms"]].append(record["scores"])
    slots = [(slot, describe(slot, streams)) for slot in manifest]
    train = [(slot["label"], x) for slot, x in slots if x is not None and slot["split"] == "train"]
    labels = sorted({slot["label"] for slot, _ in slots})
    if {label for label, _ in train} != set(labels):
        raise ValueError(f"{path}: training coverage is missing a class")
    # Set per-axis scales from training only, with shrinkage toward the common scale.
    spreads = tuple(map(pstdev, zip(*(x for _, x in train))))
    common = math.sqrt(mean(s * s for s in spreads))
    scales = [math.hypot(s, max(common / 2, 1)) for s in spreads]
    centers = {label: average([x for name, x in train if name == label]) for label in labels}
    results = []
    for slot, x in slots:
        if slot["split"] != "test":
            continue
        distances = {label: mean(((a - b) / s) ** 2 for a, b, s in zip(x, center, scales))
                     for label, center in centers.items()} if x is not None else {}
        prediction = min(distances, key=distances.get) if distances else None
        results.append(dict(slot, prediction=prediction, distances=distances))
    return {"training_coverage": {label: sum(name == label for name, _ in train) for label in labels},
            "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("vectors", type=Path, nargs="+")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    print(json.dumps({path.name: evaluate(manifest, path) for path in args.vectors}, indent=2))


if __name__ == "__main__":
    main()
