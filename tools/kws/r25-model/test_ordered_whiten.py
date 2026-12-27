import unittest
import numpy as np
from ordered_whiten import fit, predict, held_out, prefix


class WhiteTest(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(25)
        self.data = dict(x=rng.normal(size=(12, 42, 128)).astype('f'),
                         origin=np.repeat('synthetic', 12),
                         group=np.arange(12) % 3, label=np.ones(12))

    def test_identity_and_shapes(self):
        model = fit(self.data)
        self.assertEqual(model[2].shape, (6, 8, 128))
        scores = predict(model, self.data['x'])
        self.assertTrue(np.isfinite(scores).all())
        self.assertTrue(np.all(np.abs(scores) <= 1.00001))
        self.assertRaises(ValueError, prefix, (model[0], model[2]), model)

    def test_reject_field_and_degenerate_inputs(self):
        for origin in ['background', 'field']:
            self.assertRaises(ValueError, fit, dict(self.data, origin=np.repeat(origin, 12)))
        self.assertRaises(ValueError, fit, dict(self.data, x=np.zeros((12, 42, 128))))

    def test_no_held_out_leakage(self):
        view = dict(self.data, id=np.arange(12))
        initial = held_out(self.data, [view])
        altered = self.data['x'].copy()
        altered[::3] += 10
        changed = held_out(dict(self.data, x=altered), [view])
        np.testing.assert_allclose(initial[:, ::3], changed[:, ::3])
        self.assertRaises(ValueError, held_out, self.data, [view, dict(view, id=view['id'][::-1])])
        self.assertRaises(ValueError, held_out, self.data, [dict(view, group=view['group']+9)])


    def test_pair_matches_single(self):
        view = dict(self.data, id=np.arange(12))
        plain, white = held_out(self.data, [view], paired=True)
        np.testing.assert_allclose(white, held_out(self.data, [view]))
        self.assertEqual(plain.shape, (1, 12))
        self.assertTrue(np.isfinite(plain).all())

    def test_pair_prefix(self):
        center = np.zeros(128, dtype='f')
        plain = (center, np.zeros((68, 8, 128), dtype='f'))
        white = (center, np.eye(128), np.zeros((270, 8, 128), dtype='f'))
        block = prefix(plain, white)
        self.assertEqual(len(block), 1450512)
        self.assertEqual(block[279048:279056], b'LX25WHT1')
        self.assertRaises(ValueError, prefix, plain, (center + 1, *white[1:]))


if __name__ == '__main__':
    unittest.main()
