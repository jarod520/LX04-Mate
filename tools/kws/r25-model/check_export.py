"""Check exported C inference against the fit on the same views. Not an accuracy test."""
import ctypes as C
import sys
from pathlib import Path
import numpy as np
from train_tail_head import features, fit

fn = C.CDLL(str(Path(sys.argv[1]).resolve())).tail25_margin
fn.argtypes = [C.c_void_p, C.c_int]
fn.restype = C.c_float
data = [np.load(p, allow_pickle=False) for p in sys.argv[2:]]
a = np.ascontiguousarray(np.concatenate([d['x'] for d in data]), dtype=np.float32)
x = features(a)
y = np.concatenate([d['label'] for d in data]).astype(int)
w,b = fit(x, y)
expected = x@w+b
actual = np.array([fn(row.ctypes.data, 42) for row in a])
np.testing.assert_allclose(actual, expected, rtol=1e-5, atol=1e-5)
np.testing.assert_array_equal(actual >= 0, expected >= 0)
if not np.isnan(fn(None, 42)) or not np.isnan(fn(a.ctypes.data, 41)):
    raise ValueError('invalid input accepted')
print(len(a), 'C margins checked, max error', abs(actual-expected).max())
