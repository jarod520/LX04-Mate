import unittest
import numpy as np
from chain26 import align, flag_route4, rescue_mask, tv_review


class ChainTest(unittest.TestCase):
    def test_c1_observe_only_with_timing_evidence(self):
        for route, fed in [(3, 70938160), (7, 82212640)]:
            self.assertEqual(tv_review(route, 'accept', 'accept_c1', fed, [], np.empty((0,2))), 'unknown')
        ticks = np.arange(450, 5400, 320)
        def result(r, why, decision="accept"):
            return tv_review(r, decision, why, 4160, ticks, np.zeros((len(ticks), 2)))
        for r in (3, 7):
            self.assertEqual(result(r, "accept_c1"), "flag")
            self.assertEqual(result(r, "accept_c2"), "bypass")
            self.assertEqual(result(r, "accept_c1", "reject"), "bypass")
        self.assertEqual(result(7, "accept_c1+c3"), "flag")
        self.assertEqual(result(7, "accept_c3"), "bypass")
        self.assertEqual(result(0, "accept_c1"), "bypass")

    def test_label_order_and_window(self):
        a = np.zeros((56, 2))
        a[5, 0] = 8
        a[4, 1] = 12
        a[7, 1] = 7
        np.testing.assert_array_equal(align(a, np.array([48, 56])), [15, 0])

    def test_rescue_needs_complete_word_and_two_full_votes(self):
        x = np.array([[20] + [2]*7 + [8]*2]*8, float)
        h = np.tile([[.90, .90, 0], [.91, .90, .2], [.65, .6, -.2]], (8, 1, 1))
        x[1, 0] -= .01
        x[2, 7] -= .01
        x[3, 8] -= .01
        x[4, 9] -= .01
        h[5, 2, 1] = np.nan
        h[6, 0, 2] = -.001
        h[7, 1, 0] = .89
        np.testing.assert_array_equal(rescue_mask(x, h), [True] + [False]*7)
        with self.assertRaises(ValueError):
            rescue_mask(x, h[:, :2])

    def test_tv_only_with_complete_grid(self):
        t = np.arange(450, 5400, 320)
        v = np.zeros((len(t), 2))
        fed = 4160
        self.assertTrue(flag_route4(4, fed, t, v))
        self.assertFalse(flag_route4(0, fed, t, v))
        self.assertFalse(flag_route4(4, fed, t + 1, v))
        self.assertFalse(flag_route4(4, fed, t[:13], v[:13]))
        for i in np.flatnonzero((t >= fed-320) & (t <= fed+520)):
            self.assertFalse(flag_route4(4, fed, np.delete(t, i), np.delete(v, i, axis=0)))
            for row in [[10, 0], [0, 4], [np.nan, 0]]:
                v[i] = row
                self.assertFalse(flag_route4(4, fed, t, v))
            v[i] = 0
