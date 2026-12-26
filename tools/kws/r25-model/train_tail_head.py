"""Leave one speaker/group out. Exported weights use all data, never used for validation."""
import argparse, json
from pathlib import Path
import numpy as np


def fit(x, y):
    if set(y) != {0, 1}:
        raise ValueError('both labels required in each training fold')
    center = (x[y == 0].mean(0) + x[y == 1].mean(0)) / 2
    std = x.std(0).clip(.001)
    z = (x-center)/std
    weights = z.T @ np.linalg.solve(z@z.T + np.eye(len(y))*z.shape[1]*.1, 2*y-1)
    w = weights/std
    return w, -center@w


def features(x):
    if x.ndim != 3 or x.shape[1:] != (42, 128) or not np.isfinite(x).all():
        raise ValueError('expected finite 42x128 matrices')
    return x[:, -15:].astype(float).reshape(len(x), 3, 5, 128).mean(2).reshape(len(x), -1)


def evaluate(x, y, groups, origins, conditions):
    pred = np.zeros(len(y), bool)
    if len(set(groups)) < 2:
        raise ValueError('need at least two independent groups')
    for group in np.unique(groups):
        test = groups == group
        w, b = fit(x[~test], y[~test])
        pred[test] = x[test]@w+b >= 0
    # Each pair is [count passing the head, total]. No empty-group percentages.
    def counts(mask):
        return [int(sum(pred & mask)), int(sum(mask))]
    def row(mask):
        return dict(positive=counts(mask & (y == 1)), negative=counts(mask & (y == 0)))
    return {origin: dict(total=row(origins == origin),
                         by_condition={c: row((origins == origin) & (conditions == c))
                                       for c in np.unique(conditions[origins == origin])})
            for origin in np.unique(origins)}


def export(path, w, b):
    vals = ',\n'.join(f'{v:.9e}f' for v in w)
    path.write_text('#pragma once\nstatic const float tail25_w[384] = {\n'+vals+
                    '\n};\nstatic const float tail25_b = '+f'{b:.9e}f;\n', encoding='ascii')


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('data')
    p.add_argument('--export', type=Path)
    args = p.parse_args()
    d = np.load(args.data, allow_pickle=False)
    x, y = features(d['x']), d['label'].astype(int)
    print(json.dumps(evaluate(x, y, d['group'], d['origin'], d['condition']), indent=2))
    if args.export:
        export(args.export, *fit(x, y))
