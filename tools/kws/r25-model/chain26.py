"""Continuous Mandarin probe for the full call versus rivals and missing prefixes.
Diagnostic scores only. Never directly trigger the live wake path.
"""
from pathlib import Path
import numpy as np


class ChainProbe:
    def __init__(self, directory, library):
        import onnx
        from phone_probe import PhoneProbe
        from stream_margin import parameters
        # hash and label checks before using raw joiner parameters
        parameters(directory,library)
        self.model = PhoneProbe(directory,library)
        self.sequences = [seq for seq,ctx in self.model.phrases]
        target = self.sequences[0]
        self.sequences += [target[2:],target[4:]]
        groups = {}
        self.paths = []
        for seq in self.sequences:
            history = [-1,0]
            steps = []
            for token in seq:
                context = tuple(history[-2:])
                steps.append((groups.setdefault(context,len(groups)),token))
                history.append(token)
            self.paths.append(steps)
        self.dec = self.model.decoder.run(None,dict(y=np.array(list(groups),np.int64)))[0]
        graph = onnx.load(str(next(Path(directory).glob('joiner-epoch-13-*.onnx')))).graph
        p = {v.name.split('.')[-1]:onnx.numpy_helper.to_array(v) for v in graph.initializer}
        self.w = (p['weight_quantized'].astype('f') - p['weight_zero_point'])*p['weight_scale']
        self.b = p['bias']

    def scan(self, pcm):
        enc = self.model.encode(pcm)
        ends = np.arange(48,len(enc)+1,8)
        if not len(ends) or not np.isfinite(enc).all():
            raise ValueError('insufficient or nonfinite speech features')
        cache = {}
        logits = []
        for path in self.paths:
            for c,l in path:
                if (c,l) not in cache:
                    cache[c,l] = (np.tanh(enc+self.dec[c]) @ (self.w[:,l]-self.w[:,0])
                                  + self.b[l]-self.b[0])
            frames = np.stack([cache[key] for key in path],axis=1)
            logits.append(align(frames,ends))
        z = np.stack(logits,axis=1)
        return 450 + (ends//8-1)*320,np.column_stack([z[:,0],z[:,0,None]-z[:,1:]])


def align(frames, ends):
    if (len(ends)==0 or min(ends)<48 or max(ends)>len(frames)
            or not np.isfinite(frames).all()):
        raise ValueError('invalid alignment window')
    dp = np.full((len(ends),frames.shape[1]+1),-np.inf)
    dp[:,0] = 0
    for k in range(-48,0):
        dp[:,1:] = np.maximum(dp[:,1:],dp[:,:-1]+frames[ends+k])
    return dp[:,-1]


# Frozen development checks. Input rows are [target, seven margins, two
# missing-prefix margins]. No score is a calibrated probability.
POSITIONS_MS = (-240, -80, 80)


def rescue_mask(scores, heads):
    """One row per proposed tick, three verifier positions per row.

    Require complete evidence. A missing position must not silently count as
    an abstention, even if the other two agree.
    """
    s, h = np.asarray(scores), np.asarray(heads)
    if s.ndim != 2 or s.shape[1] != 10 or h.shape != (len(s), 3, 3):
        raise ValueError('expected N x 10 chain and N x 3 x 3 verifier scores')
    valid = (np.isfinite(s).all(1) & np.isfinite(h).all((1, 2))
             & (h[:, :, :2] >= 0).all((1, 2)) & (h[:, :, :2] <= 1).all((1, 2)))
    agree = (h[:, :, 0] >= .90) & (h[:, :, 1] >= .90) & (h[:, :, 2] >= 0)
    return (valid & (s[:, 0] >= 20) & (s[:, 1:8].min(1) >= 2)
            & (s[:, 8:].min(1) >= 8) & (agree.sum(1) >= 2))


def tv_review(route, decision, reason, fed_ms, ticks, scores, origin_ms=450):
    """Post-hoc TV signal only. Never subtract an acceptance on incomplete data.

    Use the original clock of the stream. Wait for *all* expected 320 ms
    ticks in the interval, without mixing streams or selecting a single peak.
    """
    # R3/R7 are separate experimental cohorts. accept_c1 can also satisfy
    # c2. With cnn=skip it is impossible to reconstruct that alternative.
    if decision != "accept" or not (
        route == 4 or (route in (3, 7) and reason == "accept_c1")
        or (route == 7 and reason == "accept_c1+c3")
    ):
        return "bypass"
    t, v = np.asarray(ticks), np.asarray(scores)
    if t.ndim != 1 or v.ndim != 2 or len(t) != len(v) or v.shape[1] < 2:
        raise ValueError('expected aligned timestamps, target and chen margin')
    if not np.isfinite([fed_ms, origin_ms]).all() or not np.isfinite(t).all():
        return "unknown"
    first, last = fed_ms - 320, fed_ms + 520
    expected = np.arange(first + (origin_ms - first) % 320, last + 1, 320)
    selected = (t >= first) & (t <= last)
    if not np.array_equal(t[selected], expected):
        return "unknown"
    window = v[selected, :2]
    if not np.isfinite(window).all():
        return "unknown"
    return "flag" if np.max(window[:, 0]) < 10 and np.max(window[:, 1]) < 4 else "keep"


def flag_route4(route, fed_ms, ticks, scores, origin_ms=450):
    return route == 4 and tv_review(route, "accept", "", fed_ms, ticks, scores, origin_ms) == "flag"


def audit_shadow(path, sample_count):
    """Only counts verified replays. Distinguish arrival from hindsight."""
    from stream.shadow_coverage import read
    from collections import Counter
    import json
    list(read(path, sample_count))  # verify event order, EOF and observation pairs
    events, times, data = [], [], []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("[shadow25-score] "):
            _, tick, score, margin = line.split()
            times.append(int(tick))
            data.append([float(score), float(margin)])
        if line.startswith("[lat] {"):
            r = json.loads(line[6:])
            if r.get("stage") == "kws_gate" and r["decision"] == "accept":
                events.append((r, len(times)))
    ticks = np.asarray(times)
    scores = np.asarray(data).reshape(-1, 2)
    counts = Counter()
    for event, received in events:
        args = (event["route"], event["decision"], event.get("reason"), event["fed_ms"])
        before = tv_review(*args, ticks[:received], scores[:received])
        after = tv_review(*args, ticks, scores)
        counts[(event["route"], before, after)] += 1
    return counts


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("log", type=Path)
    parser.add_argument("samples", type=int)
    args = parser.parse_args()
    print("route at_gate_log after_replay count")
    for key, n in sorted(audit_shadow(args.log, args.samples).items()):
        print(*key, n)
