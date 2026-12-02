"""Compare two LX04 KWS event logs from the same 16 kHz audio timeline."""

import argparse
import json
from pathlib import Path

RATE = 16000


def read_hits(path):
    events = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if len(events) < 2 or events[0]["event"] != "ready" or events[-1]["event"] != "exit":
        raise ValueError(f"{path}: expected ready and exit events")
    frames = events[-1]["fed_samples"]
    candidates = events[1:-1]
    if frames <= 0 or len(candidates) != events[-1]["detections"]:
        raise ValueError(f"{path}: incomplete KWS replay")
    previous = 0
    for candidate in candidates:
        frame = candidate["fed_samples"]
        if candidate["event"] != "keyword" or not max(previous, 1) <= frame <= frames:
            raise ValueError(f"{path}: invalid candidate cursor")
        previous = frame
    hits = [event for event in candidates if event.get("tier") == "real" and event.get("l2_passed") is True]
    return frames, len(candidates), hits


def compare(primary, reference, tolerance_samples):
    remaining = reference.copy()
    paired, primary_only = [], []
    for hit in primary:
        frame = hit["fed_samples"]
        nearest = min(
            (other for other in remaining if other["keyword"] == hit["keyword"]),
            key=lambda other: abs(other["fed_samples"] - frame),
            default=None,
        )
        if nearest is None or abs(nearest["fed_samples"] - frame) > tolerance_samples:
            primary_only.append(hit)
            continue
        remaining.remove(nearest)
        paired.append({"primary": hit, "reference": nearest})
    return {"paired": paired, "primary_only": primary_only, "reference_only": remaining}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("primary", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--tolerance-ms", type=int, default=750, help="maximum cursor difference for matching the same keyword")
    args = parser.parse_args()
    if args.tolerance_ms < 0:
        parser.error("tolerance must be nonnegative")
    try:
        frames, primary_candidates, primary = read_hits(args.primary)
        reference_frames, reference_candidates, reference = read_hits(args.reference)
        if frames != reference_frames:
            raise ValueError("replays must cover the same number of audio frames")
        matches = compare(primary, reference, args.tolerance_ms * RATE // 1000)
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))
    report = {"frames": frames, "tolerance_ms": args.tolerance_ms,
              "primary_candidates": primary_candidates, "reference_candidates": reference_candidates,
              "accepted_positions": sum(len(group) for group in matches.values()), **matches}
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
