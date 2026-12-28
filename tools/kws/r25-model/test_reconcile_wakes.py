import json
import unittest

from reconcile_wakes import Unverified, reconcile, timestamp


def event(fed, decision="reject", base=50000):
    return "[lat] "+json.dumps(dict(stage="kws_gate", fed_ms=fed,
        decision=decision, kw_end_wall_est_ms=fed+base))


def replay(*calls):
    return [event(f,"accept") for f in calls]+["[lat] "+json.dumps(dict(
        stage="kws_gate_summary", reviews=len(calls), accepted=len(calls)))]


class Coverage(unittest.TestCase):
    def compare(self, live, shadow):
        return reconcile(live,shadow,51000,61000,1000)

    def test_matching(self):
        a = self.compare([event(0),event(4320,"accept"),event(8000,"accept"),event(12000)],
                         replay(3000,5000))
        self.assertEqual((a["matched"],a["live_only"],a["replay_only"]),(1,1,1))
        self.assertEqual(a["live_minus_replay_ms"],[320])

    def test_no_live_evidence(self):
        for live in [[],[event(0)],[event(3000),event(11000)],
                     [event(0,base=90000),event(12000,base=90000)],
                     [event(0),event(12000,base=90000)],
                     [event(0),"[kws] ready in 100ms",event(13000)]]:
            with self.assertRaises(Unverified):
                self.compare(live,replay(2000))

    def test_ambiguity_and_errors(self):
        for live in [[event(4000,"accept"),event(4210,"accept")],
                     [event(3000,"score_error")],["[lat] {broken"]]:
            with self.assertRaises(Unverified):
                self.compare([event(0),*live,event(12000)],replay(3000))
        for shadow in [[],replay(11000),replay(3000,3050),replay(1000)[1:]]:
            with self.assertRaises(Unverified):
                self.compare([event(0),event(4000,"accept"),event(12000)],shadow)

    def test_timezone_required(self):
        with self.assertRaises(Unverified):
            timestamp("2000-01-01T00:00:00")


if __name__ == '__main__':
    unittest.main()
