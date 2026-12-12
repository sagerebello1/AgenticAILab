"""The web page's JavaScript engine (web/threestate.js) against the Python package and the research code.
Needs Node.js (skipped without it):

    python3 -m unittest tests.test_js_parity -v
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from threestate import model as M                     # noqa: E402
from threestate.calibrate import calibrate            # noqa: E402

NODE = shutil.which("node") or ("/opt/node22/bin/node" if os.path.exists("/opt/node22/bin/node") else None)


@unittest.skipUnless(NODE, "Node.js not installed")
class JsParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = json.load(open(os.path.join(HERE, "fixtures", "parity.json")))
        out = subprocess.run([NODE, os.path.join(HERE, "js_runner.js")], capture_output=True, text=True, check=True)
        cls.js = json.loads(out.stdout)

    def test_prices_match_research_code(self):
        worst = max(abs(a - b) for c, f in zip(self.js["cases"], self.fx["cases"])
                    for a, b in zip(c["pricesAtResearch"], f["research"]["prices"]))
        self.assertLess(worst, 1e-9)

    def test_calibration_matches_python(self):
        """Both searches in the browser land where the Python package lands."""
        st = M.Settings(self.fx["settings"])
        same_paper = same_wide = at_or_below = 0
        for c, f in zip(self.js["cases"], self.fx["cases"]):
            deal = M.Deal(**f["deal"])
            quotes = [M.Quote(q["K"], q["T"], q["call"], q["bid"], q["ask"], q["fwd"], q["disc"], q["rate"],
                              h_floor=self.fx["h_floor"]) for q in f["quotes"]]
            py_paper, py_wide = calibrate(st, deal, quotes), calibrate(st, deal, quotes, search="wide")
            same_paper += abs(c["objective"] - py_paper.cost) <= 1e-4 * (1 + py_paper.cost)
            same_wide += abs(c["wideObjective"] - py_wide.cost) <= 1e-4 * (1 + py_wide.cost)
            at_or_below += c["wideObjective"] <= f["research"]["objective"] + 1e-6
        self.assertGreaterEqual(same_paper, 38)
        self.assertGreaterEqual(same_wide, 38)
        self.assertGreaterEqual(at_or_below, 38)

    def test_greeks_and_distribution_match_python(self):
        st = M.Settings(self.fx["settings"])
        for c, f in zip(self.js["cases"], self.fx["cases"]):
            deal = M.Deal(**f["deal"])
            vals = f["research"]["params"]
            q = f["quotes"][0]
            quote = M.Quote(q["K"], q["T"], q["call"], q["bid"], q["ask"], q["fwd"], q["disc"], q["rate"],
                            h_floor=self.fx["h_floor"])
            iv = M.implied_vol(quote.mid, quote.fwd, quote.K, quote.T, quote.disc, quote.call)
            if iv is None:
                self.assertIsNone(c["extras"]["iv"])
            else:
                self.assertAlmostEqual(c["extras"]["iv"], iv, places=10)
            self.assertAlmostEqual(c["extras"]["delta"], M.delta(st, deal, vals, q["K"], q["T"], q["call"], q["rate"]), places=8)
            s = M.state(st, deal, vals, 0.25)
            for k in ("p", "F", "w_c", "w_b", "w_p", "m_p", "tau_c"):
                self.assertAlmostEqual(c["extras"]["state"][k], s[k], places=10)
            d = M.distribution(st, deal, vals, 0.5, [m * deal.spot for m in (0.5, 0.8, 1.0, 1.2)])
            for a, b in zip(c["extras"]["dist"]["broken"] + c["extras"]["dist"]["pending"], d["broken"] + d["pending"]):
                self.assertAlmostEqual(a, b, delta=1e-10 * (1 + abs(b)))


if __name__ == "__main__":
    unittest.main()
