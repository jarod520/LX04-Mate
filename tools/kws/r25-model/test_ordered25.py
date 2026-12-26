"""Ordered alignment and negative control checks with no household data."""
import unittest
import numpy as np
from ordered25 import fit,prefix,score


class OrderedTest(unittest.TestCase):
    def setUp(self):
        self.model=np.zeros(128,np.float32),np.eye(8,128,dtype=np.float32)[None]

    def test_order_and_padding(self):
        x=np.zeros((3,42,128),np.float32)
        x[0,8:24:2]=self.model[1][0]
        x[1]=x[0,::-1]
        np.testing.assert_allclose(score(self.model,x),[1,.125,0])

    def test_one_frame_cannot_cover_two_bins(self):
        x=np.zeros((1,42,128),np.float32)
        x[0,18,0]=1
        self.model[1][:]=self.model[1][:,0:1]
        np.testing.assert_allclose(score(self.model,x),[.125])

    def test_all_bins_required(self):
        x=-np.ones((1,42,128),np.float32)
        np.testing.assert_allclose(score(self.model,x),[-1/np.sqrt(128)],rtol=1e-6)

    def test_validation(self):
        x=np.zeros((1,42,128),np.float32)
        for origin in ('human','background'):
            with self.assertRaises(ValueError):
                fit(dict(x=x,origin=np.array([origin]),label=np.ones(1)),[])
        with self.assertRaises(ValueError):
            prefix(self.model)
        x[0,2,3]=np.nan
        with self.assertRaises(ValueError):
            score(self.model,x)


if __name__=='__main__':
    unittest.main()
