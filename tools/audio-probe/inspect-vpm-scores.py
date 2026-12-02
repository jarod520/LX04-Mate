#!/usr/bin/env python3
"""Summarize LX04 stock scores or align diagnostic vectors to decoder time."""

import argparse
import json
import re
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path


# Observed on the clean stock wake phrase on firmware 1763530915.
# Slot zero also dominated the clean out-of-vocabulary controls.
STOCK_SEQUENCE = (1, 2, 3, 4, 5, 6, 1, 7)


def score_batches(trace, trace_cursors=False):
    starts = {}
    batches = defaultdict(list)
    events = re.compile(r"decodermain\.cpp:\d+\]\[(\d+)\]"
                        r"(AC_score seg_start = |ACScore_BatchEval:)(\d+)([^\r\n]*)")
    cursors = re.compile(r"\bfeatFrame:(\d+),wavFrame:(\d+)\b")
    for match in events.finditer(trace.read_text(encoding="utf-8", errors="replace")):
        identifier, event, value, suffix = match.groups()
        identifier, value = int(identifier), int(value)
        if event.startswith("AC_score "):
            starts[identifier] = value
            continue
        start = starts.pop(identifier, None)
        if start is None or value not in (1, 2):
            raise ValueError(f"{trace}: unsupported score batch for session {identifier}")
        metadata = {}
        if trace_cursors:
            cursor_match = cursors.search(suffix)
            if not cursor_match:
                raise ValueError(f"{trace}: missing trace cursors for session {identifier}, frame {start}")
            feat_frame, wav_frame = map(int, cursor_match.groups())
            metadata = {"batch_feature_cursor_frame": feat_frame, "batch_wave_cursor_frame": wav_frame}
        batches[identifier].append((start, value, metadata))
    if not batches:
        raise ValueError(f"{trace}: no acoustic score batch records")
    return batches


def timed_scores(identifier, rows, batches):
    if len(rows) != len(batches) * 2:
        raise ValueError(f"session {identifier}: unexpected score row count for trace batches")
    stream = identifier >> 24
    for (start, count, metadata), first, second in zip(batches, rows[::2], rows[1::2]):
        if first != second:
            raise ValueError(f"session {identifier}, frame {start}: expected paired score rows")
        for frame in range(start, start + count):
            yield {"stream": stream, "session_id": identifier, "decoder_frame": frame,
                   "decoder_time_ms": frame * 10, "scores": first, **metadata}


def inspect(directory, trace=None, dimensions=8, *, trace_cursors=False):
    paths = sorted(directory.glob("ams_*.txt"))
    if not paths:
        raise ValueError(f"{directory}: no score files")
    streams = {}
    records = []
    batches = score_batches(trace, trace_cursors) if trace else {}
    for path in paths:
        try:
            identifier = int(path.stem.removeprefix("ams_"))
        except ValueError as exc:
            raise ValueError(f"{path}: invalid session identifier") from exc
        rows = []
        winners = []
        tied_frames = 0
        for line_number, line in enumerate(path.read_text().splitlines(), 1):
            if not line.strip():
                continue
            try:
                scores = tuple(map(int, line.split()))
                if len(scores) != dimensions:
                    raise ValueError
            except ValueError as exc:
                raise ValueError(f"{path}:{line_number}: expected {dimensions} integer scores") from exc
            rows.append(scores)
            if trace:
                continue
            highest = max(scores)
            tied_frames += scores.count(highest) > 1
            winners.append(scores.index(highest))
        if trace:
            records.extend(timed_scores(identifier, rows, batches.pop(identifier, [])))
            continue
        if not winners:
            continue
        counts = Counter(winners)
        runs = [(slot, sum(1 for _ in frames)) for slot, frames in groupby(winners)]
        slots = [slot for slot, _ in runs]
        length = len(STOCK_SEQUENCE)
        occurrences = sum(tuple(slots[i:i + length]) == STOCK_SEQUENCE
                          for i in range(len(slots) - length + 1))
        streams.setdefault(identifier >> 24, []).append({
            "session": path.stem,
            "frames": len(winners),
            "winner_counts": [counts[slot] for slot in range(8)],
            "winner_ties": tied_frames,
            "runs": runs,
            "stock_sequence_occurrences": occurrences,
        })
    if batches:
        raise ValueError(f"{directory}: missing score files for sessions {sorted(batches)}")
    if trace and records:
        return records
    if not streams:
        raise ValueError(f"{directory}: no score frames")
    return {
        "stock_sequence": STOCK_SEQUENCE,
        "streams": {stream: {
            "frames": sum(session["frames"] for session in sessions),
            "winner_counts": [sum(session["winner_counts"][slot] for session in sessions) for slot in range(8)],
            "stock_sequence_occurrences": sum(session["stock_sequence_occurrences"] for session in sessions),
            "sessions": sessions,
        } for stream, sessions in sorted(streams.items())},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scores", type=Path)
    parser.add_argument("--trace", type=Path,
                        help="decoder log from the same replay; emit timed JSONL instead of summary")
    parser.add_argument("--dimensions", type=int, choices=(8, 256), default=8,
                        help="use 256 with --trace for the relu3 diagnostic graph")
    parser.add_argument("--trace-cursors", action="store_true",
                        help="include SDK batch feature and waveform cursors with --trace")
    args = parser.parse_args()
    if args.trace_cursors and not args.trace:
        parser.error("--trace-cursors requires --trace")
    if args.dimensions != 8 and not args.trace:
        parser.error("--dimensions 256 requires --trace")
    try:
        result = inspect(args.scores, args.trace, args.dimensions, trace_cursors=args.trace_cursors)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.trace:
        for record in result:
            print(json.dumps(record, separators=(",", ":")))
    else:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
