"""Regression checks for offline observation accounting."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shadow_coverage import read

LOG = """[shadow25-score] 4290 -7.3 1.5
[shadow25] fed=4160 original=1 tick=4290 target=-7.3 margin=1.5
[shadow25] fed=4160 original=1 tick=4610 missing
[lat] {"stage":"kws_gate","fed_ms":4160,"route":4,"decision":"accept"}
[shadow25-score] 4610 -6.8 1
[shadow25-input] bytes=192000 eof=1
[lat] {"stage":"kws_gate_summary","reviews":1,"accepted":1}
"""


class Accounting(unittest.TestCase):
    def parse(self, text):
        with TemporaryDirectory() as d:
            path=Path(d)/'test.log'
            path.write_text(text,encoding='utf8')
            return list(read(path,96000))

    def test_delayed(self):
        self.assertEqual(self.parse(LOG),[(4160,4,1,(-7.3,1.5),None,(-6.8,1.0))])

    def test_lost(self):
        self.assertIsNone(self.parse(LOG.replace('[shadow25-score] 4610 -6.8 1',''))[0][-1])

    def test_reject_bad_run(self):
        for before,after in [('192000','190000'),('eof=1','eof=0'),
                             ('original=1','original=0'),('tick=4610','tick=4930'),
                             ('"reviews":1','"reviews":2'),('target=-7.3','target=nan'),
                             ('-6.8','inf'),('margin=1.5','margin=0.5'),
                             ('missing',''),('accepted":1','accepted":0')]:
            with self.subTest(before=before), self.assertRaises(ValueError):
                self.parse(LOG.replace(before,after))
        with self.assertRaises(ValueError):
            self.parse(LOG+'{"event":"exit","fed_samples":16}\n')


if __name__=='__main__':
    unittest.main()
