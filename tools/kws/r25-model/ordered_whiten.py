"""Offline within-bin whitening for ordered25. Never enroll field calls."""
import argparse
import numpy as np
from ordered25 import fit as plain_fit, score, tensor, unit


def targets(data):
    x = tensor(data['x'])
    origin = np.asarray(data['origin'])
    label = np.asarray(data['label']).astype(float)
    if origin.shape != (len(x),) or label.shape != origin.shape:
        raise ValueError('misaligned training data')
    if not set(origin) <= {'synthetic', 'background'} or not set(label) <= {0, 1}:
        raise ValueError('unexpected training source or label')
    if np.any(origin[label == 1] != 'synthetic') or not np.any(label == 1):
        raise ValueError('synthetic positives required')
    return x[label == 1]


def fit(base, augment=()):
    rows = [targets(base)]
    for extra in augment:
        if np.any(np.asarray(extra['origin']) != 'synthetic'):
            raise ValueError('synthetic augmentation only')
        rows.append(targets(extra))
    center = base['x'].astype(np.float32).mean((0, 1))
    bins = np.concatenate(rows)[:, -24:].reshape(-1, 8, 3, 128).mean(2) - center
    residual = (bins - bins.mean(0)).reshape(-1, 128)
    eig, vec = np.linalg.eigh(residual.T @ residual / len(residual))
    if eig.mean() <= 1e-10:
        raise ValueError('no within-bin variation')
    transform = (vec * (eig.clip(0) + .1 * eig.mean()) ** -.5) @ vec.T
    return center, transform, unit(bins[::2] @ transform)


def predict(model, x):
    center, transform, refs = model
    projected = (tensor(x) - center) @ transform
    # Limit memory for larger reference sets.
    zero = np.zeros(128, np.float32)
    return np.concatenate([score((zero, refs), projected[i:i+8])
                           for i in range(0, len(x), 8)])


def held_out(base, views, paired=False):
    if not views:
        raise ValueError('missing evaluation views')
    first = views[0]
    n = len(first['id'])
    if n == 0 or len(set(first['id'])) != n:
        raise ValueError('empty or duplicate ids')
    for view in views:
        for key in ('id', 'group', 'label'):
            if view[key].shape != (n,) or not np.array_equal(first[key], view[key]):
                raise ValueError('unaligned views')
        if len(tensor(view['x'])) != n:
            raise ValueError('feature count mismatch')
    if not set(first['label'].astype(float)) <= {0, 1}:
        raise ValueError('binary evaluation labels required')
    out = np.empty((len(views), n))
    plain = np.empty_like(out) if paired else None
    for group in np.unique(first['group']):
        keep = base['group'] != group
        if not np.any((~keep) & (base['label'].astype(int) == 1)):
            raise ValueError('unknown training speaker')
        # No augmentation in folds without independent speaker identities.
        training = {k: base[k][keep] for k in ('x', 'origin', 'label')}
        test = first['group'] == group
        x = np.concatenate([v['x'][test] for v in views])
        out[:, test] = predict(fit(training), x).reshape(len(views), -1)
        if paired:
            plain[:, test] = score(plain_fit(training, []), x).reshape(len(views), -1)
    return (plain, out) if paired else out


def prefix(plain, white):
    from ordered25 import prefix as ordered_prefix
    center, transform, refs = white
    if not np.array_equal(plain[0], center):
        raise ValueError('center mismatch')
    if transform.shape != (128, 128) or refs.shape != (270, 8, 128):
        raise ValueError('expected 270 whitened references')
    if not np.isfinite(transform).all() or not np.isfinite(refs).all():
        raise ValueError('invalid weights')
    return (ordered_prefix(plain) + b'LX25WHT1' +
            transform.T.astype('<f4').tobytes() + refs.astype('<f4').tobytes())


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('base')
    parser.add_argument('views', nargs='+')
    args = parser.parse_args()

    def load(path):
        with np.load(path, allow_pickle=False) as data:
            return dict(data)

    views = [load(p) for p in args.views]
    plain, scores = held_out(load(args.base), views, paired=True)
    for label in (0, 1):
        selected = views[0]['label'].astype(int) == label
        rows = scores[:, selected]
        joint = (rows < .38) & (plain[:, selected] < .47)
        print(label, 'n', rows.shape[1], 'below 0.38', (rows < .38).sum(1), 'joint', joint.sum(1))
