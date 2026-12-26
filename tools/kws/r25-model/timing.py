"""Test timing drift without counting three views of one utterance as three samples."""
import argparse
import numpy as np
from train_tail_head import fit, features, export
from pathlib import Path


def run(paths, output):
    raw = []
    meta = None
    for path in paths:
        with np.load(path, allow_pickle=False) as d:
            current = np.stack([d[k] for k in ('id','label','group','condition','origin')])
            if meta is not None and not np.array_equal(meta, current):
                raise ValueError('shifted manifests do not match')
            if set(d['origin']) != {'synthetic'}:
                raise ValueError('timing experiment restricted to synthetic fixtures')
            meta = current
            raw.append(features(d['x']))
    x = np.stack(raw)
    y = meta[1].astype(int)
    g = meta[2]
    for augmented in (False, True):
        train = x if augmented else x[:1]
        pred = np.zeros(x.shape[:2], bool)
        for group in np.unique(g):
            test = g == group
            w, b = fit(train[:, ~test].reshape(-1, 384), np.tile(y[~test], len(train)))
            pred[:, test] = x[:, test]@w+b >= 0
        for path, row in zip(paths, pred):
            print('augmented' if augmented else 'base', path.name,
                  'positive', row[y == 1].sum(), '/', sum(y == 1),
                  'negative', row[y == 0].sum(), '/', sum(y == 0))
    if output:
        export(output, *fit(x.reshape(-1,384), np.tile(y,len(x))))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('views', nargs=3, type=Path, help='nominal early late')
    parser.add_argument('--export', type=Path)
    args = parser.parse_args()
    run(args.views, args.export)
