import numpy as np
import unittest

from paired_background import generate, fit, predict


class PairedTests(unittest.TestCase):
    def test_splits_and_levels(self):
        rng = np.random.default_rng(7)
        calls = [(i,rng.normal(size=14000)) for i in range(9)]
        noises = [rng.normal(size=28160) for _ in range(48)]
        seen = set()
        for row,x in generate(calls,calls,noises,12):
            label,g,b,pair,lag,snr,held = row
            self.assertLessEqual(abs(x.astype(float)).max(),30000)
            self.assertEqual(g in (4,5,8),bool(held))
            self.assertEqual(b>=32,bool(held))
            if label==2:
                seen.add(snr)
        self.assertEqual(seen,{-3,0,3,6,12,20})

    def test_isolation_and_mismatch(self):
        x = np.random.default_rng(9).normal(size=(12,42,128))
        m = np.array([(label,4 if i>3 else 0,32 if i>3 else 0,i,0,6,int(i>3))
                      for i in range(6) for label in (1,0)])
        a = fit(x,m)
        x[-4:] += 100
        np.testing.assert_array_equal(a[2],fit(x,m)[2])
        self.assertTrue(np.isfinite(predict(a,x)).all())
        broken = m.copy()
        broken[0,2] = 32
        self.assertRaises(ValueError,fit,x,broken)
        self.assertRaises(ValueError,fit,x[1:],m[1:])


if __name__ == '__main__':
    unittest.main()
