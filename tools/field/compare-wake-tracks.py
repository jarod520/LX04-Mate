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



def score_marked_replay(path, frames, primary, reference):
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    keyword = manifest["keyword"]
    prompts = manifest["prompts"]
    schedule = [(i + 1, (20 + i * 8) * RATE) for i in range(10)]
    window_seconds = 6
    if (manifest["sample_rate"] != RATE or manifest["frames"] != frames or frames != 120 * RATE
            or not isinstance(keyword, str) or not keyword.strip()
            or [(prompt["attempt"], prompt["frame"]) for prompt in prompts] != schedule):
        raise ValueError(f"{path}: expected the 120-second marked wake capture schedule")

    tracks = {}
    matched = set()
    for name, hits in (("primary", primary), ("reference", reference)):
        track_matched, unprompted, duplicates, other = set(), [], [], []
        for hit in hits:
            if hit["keyword"] != keyword:
                other.append(hit)
                continue
            cursor = hit["fed_samples"]
            attempt = next(
                (number for number, start in schedule if start <= cursor < start + window_seconds * RATE), None
            )
            if attempt is None:
                unprompted.append(hit)
            elif attempt in track_matched:
                duplicates.append(hit)
            else:
                track_matched.add(attempt)
        tracks[name] = {"matched_attempts": sorted(track_matched), "unprompted": unprompted,
                        "duplicates": duplicates, "other_keywords": other}
        matched.update(track_matched)
    return {"keyword": keyword, "matched_attempts": sorted(matched),
            "missed_attempts": [number for number, _ in schedule if number not in matched],
            "reference_kind": "capture_prompt_schedule",
            "response_window_ms": window_seconds * 1000, **tracks}


def score_reviewed_replay(path, frames, primary, reference):
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    keyword = manifest["keyword"]
    windows = manifest["windows"]
    tail_ms = manifest.get("response_tail_ms", 400)
    if (manifest["sample_rate"] != RATE or manifest["frames"] != frames
            or not isinstance(keyword, str) or not keyword.strip()
            or type(tail_ms) is not int or not 0 <= tail_ms <= 6000):
        raise ValueError(f"{path}: invalid reviewed capture metadata")
    previous_end = 0
    ranges = []
    for index, window in enumerate(windows, 1):
        start, end = window["start_frame"], window["end_frame"]
        kind = window["kind"]
        if (type(start) is not int or type(end) is not int
                or not previous_end <= start < end <= frames
                or kind not in ("speech", "background")):
            raise ValueError(f"{path}: invalid reviewed window {index}")
        previous_end = end
        ranges.append((start, end, kind))
    speech_ids = [i for i, (_, _, kind) in enumerate(ranges, 1) if kind == "speech"]
    tail_frames = tail_ms * RATE // 1000
    results = {}
    for name, hits in (("primary", primary), ("reference", reference)):
        matched, duplicates, background, unreviewed = set(), [], [], []
        other_keywords = []
        for hit in hits:
            if hit["keyword"] != keyword:
                other_keywords.append(hit)
                continue
            cursor = hit["fed_samples"]
            for index, (start, end, kind) in enumerate(ranges, 1):
                next_start = ranges[index][0] if index < len(ranges) else frames + 1
                if kind == "speech" and start <= cursor < min(end + tail_frames, next_start):
                    if index in matched:
                        duplicates.append(hit)
                    matched.add(index)
                    break
                if kind == "background" and start <= cursor < end:
                    background.append(hit)
                    break
            else:
                unreviewed.append(hit)
        results[name] = {"matched_windows": sorted(matched),
                         "missed_windows": [i for i in speech_ids if i not in matched],
                         "duplicate_hits": duplicates, "background_hits": background,
                         "unreviewed_hits": unreviewed, "other_keywords": other_keywords}
    primary_windows = set(results["primary"]["matched_windows"])
    reference_windows = set(results["reference"]["matched_windows"])
    return {"keyword": keyword, "reference_kind": "reviewed_audio_windows",
            "speech_windows": speech_ids, "response_tail_ms": tail_ms,
            "both_matched_windows": sorted(primary_windows & reference_windows),
            "either_matched_windows": sorted(primary_windows | reference_windows), **results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("primary", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--tolerance-ms", type=int, default=750, help="maximum cursor difference for matching the same keyword")
    parser.add_argument("--prompts", type=Path, help="measure overlap with scheduled prompts, whose times are not speech annotations")
    parser.add_argument("--reviewed", type=Path, help="score independently reviewed speech and background windows")
    args = parser.parse_args()
    if args.tolerance_ms < 0:
        parser.error("tolerance must be nonnegative")
    try:
        frames, primary_candidates, primary = read_hits(args.primary)
        reference_frames, reference_candidates, reference = read_hits(args.reference)
        if frames != reference_frames:
            raise ValueError("replays must cover the same number of audio frames")
        matches = compare(primary, reference, args.tolerance_ms * RATE // 1000)
        marked = score_marked_replay(args.prompts, frames, primary, reference) if args.prompts else None
        reviewed = score_reviewed_replay(args.reviewed, frames, primary, reference) if args.reviewed else None
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.error(str(error))
    report = {"frames": frames, "tolerance_ms": args.tolerance_ms,
              "primary_candidates": primary_candidates, "reference_candidates": reference_candidates,
              "accepted_positions": sum(len(group) for group in matches.values()), **matches}
    if marked is not None:
        report["marked_replay"] = marked
    if reviewed is not None:
        report["reviewed_replay"] = reviewed
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
