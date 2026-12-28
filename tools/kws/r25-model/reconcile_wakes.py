"""Compare complete replay and live wake logs on a supplied audio timebase.

Use one uninterrupted live epoch and one replay. The offset is the live
fed_ms at replay sample zero. The interval is [start, end). Wall estimates
only validate epoch and coverage. Replay wall times are processing times.
This checks gate decisions, not human intent or whether audio was played.
"""
import argparse
from bisect import bisect_left, bisect_right
from datetime import datetime
import json
import sys


WALL_GUARD_MS = 15000


class Unverified(Exception):
    """Only fixed diagnostic codes are safe to publish."""


def integer(item, key):
    value = item.get(key)
    if type(value) is not int or value < 0:
        raise Unverified('invalid_' + key)
    return value


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise Unverified('duplicate_json_key')
    return obj


def read_events(lines, live):
    rows = []
    summary = None
    previous = None
    for line in lines:
        line = line.lstrip('\ufeff \t')
        if rows and line.startswith('[kws] ready in '):
            raise Unverified('restart_marker')
        if '[lat]' not in line:
            continue
        if not line.startswith('[lat]'):
            raise Unverified('interleaved_latency_record')
        try:
            item = json.loads(line[5:], object_pairs_hook=unique_keys)
        except (ValueError, RecursionError):
            raise Unverified('malformed_latency_record') from None
        if not isinstance(item, dict) or not isinstance(item.get('stage'), str):
            raise Unverified('missing_stage')
        if item['stage'] not in ('kws_gate', 'kws_gate_summary'):
            continue
        if summary is not None:
            raise Unverified('multiple_epochs')
        if item['stage'] == 'kws_gate_summary':
            summary = (integer(item, 'reviews'), integer(item, 'accepted'))
            continue
        decision = item.get('decision')
        if decision not in ('accept', 'reject', 'score_error'):
            raise Unverified('unknown_decision')
        fed = integer(item, 'fed_ms')
        wall = integer(item, 'kw_end_wall_est_ms') if live else None
        if live and 'decision_wall_ms' in item:
            stamp = integer(item, 'decision_wall_ms')
            if previous is not None and stamp < previous:
                raise Unverified('wall_clock_reversed')
            previous = stamp
        rows.append((fed, wall, decision))
    if not live and summary is None:
        raise Unverified('replay_summary_required')
    if summary is not None and summary != (len(rows), sum(d == 'accept' for _, _, d in rows)):
        raise Unverified('incomplete_log')
    return rows


def reconcile(live, replay, start_ms, end_ms, offset_ms, tolerance_ms=500):
    """Raise Unverified instead of labeling unobserved or ambiguous events."""
    if any(type(n) is not int for n in (start_ms, end_ms, offset_ms, tolerance_ms)):
        raise Unverified('integer_ms_required')
    if start_ms >= end_ms or offset_ms < 0 or not 0 <= tolerance_ms <= 500:
        raise Unverified('invalid_interval_offset_or_tolerance')
    duration = end_ms - start_ms
    field = read_events(live, True)
    if not field:
        raise Unverified('no_live_records')
    # A short delay from segment rotation and audio buffering is normal.
    # Never use this loose guard for event matches.
    walls = [w for _, w, _ in field]
    bases = [w - f for f, w, _ in field]
    if max(bases) - min(bases) > WALL_GUARD_MS:
        raise Unverified('restart_or_clock_discontinuity')
    if max(walls) < start_ms or min(walls) > end_ms:
        raise Unverified('wrong_wall_epoch')
    if min(walls) > start_ms or max(walls) < end_ms:
        raise Unverified('insufficient_wall_coverage')
    if max(abs(base + offset_ms - start_ms) for base in bases) > WALL_GUARD_MS:
        raise Unverified('offset_inconsistent_with_live_epoch')
    aligned = [(f - offset_ms, d) for f, _, d in field]
    if min(f for f, _ in aligned) > 0 or max(f for f, _ in aligned) < duration:
        raise Unverified('insufficient_audio_coverage')

    shadow = read_events(replay, False)
    if any(f >= duration for f, _, _ in shadow):
        raise Unverified('replay_outside_window')
    if any(d == 'score_error' for _, _, d in shadow) or any(
            d == 'score_error' and 0 <= f < duration for f, d in aligned):
        raise Unverified('gate_score_error')
    calls = sorted(f for f, _, d in shadow if d == 'accept')
    nearby = sorted(f for f, d in aligned if d == 'accept'
                    and -tolerance_ms <= f < duration + tolerance_ms)
    used = set()
    deltas = []
    for f in calls:
        left = bisect_left(nearby, f - tolerance_ms)
        right = bisect_right(nearby, f + tolerance_ms)
        if left == right:
            continue
        if right - left != 1 or left in used:
            raise Unverified('ambiguous_match')
        if not 0 <= nearby[left] < duration:
            raise Unverified('ambiguous_window_boundary')
        used.add(left)
        deltas.append(nearby[left] - f)
    total = sum(0 <= f < duration for f in nearby)
    return dict(status='verified', live_accepts=total, replay_accepts=len(calls),
                matched=len(used), live_only=total - len(used),
                replay_only=len(calls) - len(used), live_minus_replay_ms=deltas)


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None or dt.microsecond % 1000:
        raise Unverified('timezone_and_ms_precision_required')
    return round(dt.timestamp() * 1000)


def lines(path):
    if path == '-':
        yield from sys.stdin
    else:
        with open(path, encoding='utf-8-sig') as stream:
            yield from stream


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('live', help='live log, or - for stdin')
    parser.add_argument('replay', help='complete replay log with summary')
    parser.add_argument('--start', required=True, help='ISO 8601 timestamp with UTC offset')
    parser.add_argument('--end', required=True, help='exclusive ISO 8601 timestamp with UTC offset')
    parser.add_argument('--offset-ms', required=True, type=int,
                        help='live fed_ms minus replay fed_ms')
    parser.add_argument('--tolerance-ms', type=int, default=500)
    args = parser.parse_args()
    try:
        result = reconcile(lines(args.live), lines(args.replay), timestamp(args.start),
                           timestamp(args.end), args.offset_ms, args.tolerance_ms)
    except Unverified as err:
        result = dict(status='unverified', reason=str(err))
    except (ValueError, OSError, OverflowError):
        result = dict(status='unverified', reason='input_error')
    print(json.dumps(result))
    return 0 if result['status'] == 'verified' else 2


if __name__ == '__main__':
    raise SystemExit(main())
