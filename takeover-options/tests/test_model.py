"""Tests of the three-state model and its calibrator. Standard library only:

    python3 -m unittest discover -s tests -v          (from takeover-options/)
"""
import json
import math
import os
import random
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from threestate import model as M                                      # noqa: E402
from threestate.calibrate import calibrate, Problem, objective          # noqa: E402
from threestate.settings import load, available                        # noqa: E402
from threestate.board import clean_quotes                              # noqa: E402

FX = json.load(open(os.path.join(HERE, "fixtures", "parity.json")))


def fixture_case(c):
    deal = M.Deal(**c["deal"])
    quotes = [M.Quote(q["K"], q["T"], q["call"], q["bid"], q["ask"], q["fwd"], q["disc"], q["rate"],
                      h_floor=FX["h_floor"]) for q in c["quotes"]]
    return deal, quotes


class ResearchParity(unittest.TestCase):
    """Against the paper's own code (scipy), on forty public snapshots of takeover targets."""

    def setUp(self):
        self.st = M.Settings(FX["settings"])

    def test_prices_match_research_code(self):
        worst = 0.0
        for c in FX["cases"]:
            deal, quotes = fixture_case(c)
            prices = M.price_quotes(self.st, deal, c["research"]["params"], quotes)
            worst = max(worst, max(abs(a - b) for a, b in zip(prices, c["research"]["prices"])))
        self.assertLess(worst, 1e-9)

    def test_paper_search_lands_on_research_solution(self):
        """The default search starts where the research code starts; it should find the same solution."""
        same = 0
        for c in FX["cases"]:
            deal, quotes = fixture_case(c)
            fit = calibrate(self.st, deal, quotes)
            sd = {k: self.st.priors[k][1] for k in fit.vals}
            gap = max(abs(fit.vals[k] - c["research"]["params"][k]) / sd[k] for k in fit.vals)
            same += gap < 0.05
        self.assertGreaterEqual(same, 30, "%d of 40 fits within 0.05 prior scales of the research solution" % same)

    def test_wide_search_reaches_research_objective(self):
        ok = 0
        for c in FX["cases"]:
            deal, quotes = fixture_case(c)
            fit = calibrate(self.st, deal, quotes, search="wide")
            ok += fit.cost <= c["research"]["objective"] + 1e-6
        self.assertGreaterEqual(ok, 38, "%d of 40 fits at or below the research code's objective" % ok)


class ModelIdentities(unittest.TestCase):
    def setUp(self):
        self.st = load("production")
        rnd = random.Random(3)
        self.cases = []
        for _ in range(60):
            cash = rnd.uniform(10, 200)
            ratio = rnd.choice([0.0, 0.0, rnd.uniform(0.2, 1.5)])
            acq = rnd.uniform(20, 150) if ratio else 0.0
            offer = cash + ratio * acq
            deal = M.Deal(spot=offer * rnd.uniform(0.85, 0.99), r=rnd.uniform(0.0, 0.05), cash=cash,
                          s_pre=offer / rnd.uniform(1.15, 1.6), mkt_move=rnd.uniform(0.9, 1.15),
                          vol_ref=rnd.uniform(0.2, 0.7), q_div=rnd.choice([0.0, 0.01]), ratio=ratio, acq_price=acq,
                          acq_vol=rnd.uniform(0.2, 0.4) if ratio else 0.0)
            vals = {k: m + rnd.uniform(-1, 1) * s for k, (m, s) in self.st.priors.items()}
            self.cases.append((deal, vals))

    def test_closing_probability_reproduces_stock_price(self):
        for deal, vals in self.cases:
            c = M.state(self.st, deal, vals, 0.25)
            if 0 < c["p_raw"] < 1:
                s_ex = deal.spot * math.exp(-deal.q_div * c["mean_wait"])
                self.assertAlmostEqual(c["p"] * c["pv_off"] + (1 - c["p"]) * c["F"], s_ex, places=9)

    def test_states_average_to_the_forward(self):
        for deal, vals in self.cases:
            for T in (0.05, 0.3, 1.0):
                c = M.state(self.st, deal, vals, T)
                if c["infeasible"] == 0:
                    self.assertAlmostEqual(c["w_c"] * c["m_c"] + c["w_b"] * c["m_b"] + c["w_p"] * c["m_p"], c["fwd"], places=8)
                self.assertAlmostEqual(c["w_c"] + c["w_b"] + c["w_p"], 1.0, places=12)

    def test_distribution_has_unit_mass(self):
        for deal, vals in self.cases[:15]:
            n, lo, hi = 6000, math.log(deal.spot * 0.02), math.log(deal.spot * 6)
            xs = [math.exp(lo + (hi - lo) * i / n) for i in range(n + 1)]
            d = M.distribution(self.st, deal, vals, 0.5, xs)
            dens = [a + b for a, b in zip(d["broken"], d["pending"])]
            area = sum(0.5 * (dens[i] + dens[i + 1]) * (xs[i + 1] - xs[i]) for i in range(n))
            self.assertAlmostEqual(area + sum(w for _, w in d["closed"]), 1.0, places=3)

    def test_prices_respect_no_arbitrage_bounds(self):
        for deal, vals in self.cases:
            for T in (0.05, 0.5):
                for K in (0.7 * deal.spot, deal.spot, 1.05 * deal.offer):
                    q = M.make_quote(deal, K, T, True, 0, 0)
                    call = M.price_option(self.st, deal, vals, K, T, True)
                    put = M.price_option(self.st, deal, vals, K, T, False)
                    self.assertGreaterEqual(call, -1e-12)
                    self.assertGreaterEqual(put, -1e-12)
                    self.assertLessEqual(put, K + 1e-9)
                    self.assertLessEqual(call, q.fwd * 1.0 + 1e-9)

    def test_calibration_recovers_known_parameters(self):
        rnd = random.Random(11)
        for deal, vals in self.cases[:6]:
            quotes = []
            for T in (0.08, 0.25, 0.6):
                fwd = deal.spot * math.exp((deal.r - deal.q_div) * T)
                for k in (0.8, 0.9, 0.97, 1.03):
                    K = round(fwd * k, 1)
                    call = K >= fwd
                    p = M.price_option(self.st, deal, vals, K, T, call)
                    if p > 0.05:
                        quotes.append(M.make_quote(deal, K, T, call, p - 0.02, p + 0.02))
            if len(quotes) < 4:
                continue
            fit = calibrate(self.st, deal, quotes)
            self.assertTrue(fit.calibrated)
            self.assertLess(fit.mean_abs_error, 0.35)
            self.assertAlmostEqual(fit.summary()["p_close"], M.state(self.st, deal, vals, 0.25)["p"], delta=0.06)

    def test_fit_without_quotes_respects_stock_price(self):
        deal = M.Deal(spot=166.0, r=0.043, cash=167.0, s_pre=117.0, mkt_move=1.05, vol_ref=0.44)
        paper = calibrate(self.st, deal, [])
        board = calibrate(self.st, deal, [], min_quotes=0)
        self.assertFalse(paper.calibrated)
        self.assertEqual(board.basis, "stock price and priors")
        self.assertGreater(paper.summary()["p_raw"], 1.0)              # priors alone contradict the stock price
        self.assertLess(board.summary()["p_raw"], paper.summary()["p_raw"])
        self.assertLess(board.summary()["expected_wait_years"], paper.summary()["expected_wait_years"])


class Filters(unittest.TestCase):
    def test_filters(self):
        class Flat:
            def rate(self, d, T):
                return 0.04
        import datetime as dt
        deal = M.Deal(spot=100.0, r=0.04, cash=105.0, s_pre=80.0, mkt_move=1.0, vol_ref=0.3)
        day = dt.date(2026, 12, 11)
        exp = "2027-01-15"
        raw = [(exp, 95.0, False, 0.40, 0.60),      # kept
               (exp, 95.0, True, 6.0, 6.4),         # in the money
               (exp, 90.0, False, 0.0, 0.20),       # one-sided
               (exp, 85.0, False, 0.01, 0.05),      # mid below 5 cents
               (exp, 110.0, True, 0.10, 0.50),      # spread wider than the mid
               ("2026-12-14", 95.0, False, 0.4, 0.6)]   # expires in 3 days
        quotes, dropped = clean_quotes(raw, deal, day, Flat())
        self.assertEqual(len(quotes), 1)
        self.assertEqual(dropped["in_the_money"], 1)
        self.assertEqual(dropped["one_sided"], 1)
        self.assertEqual(dropped["too_cheap"], 1)
        self.assertEqual(dropped["too_wide"], 1)
        self.assertEqual(dropped["expiry"], 1)


class Packaging(unittest.TestCase):
    def test_settings_files(self):
        names = available()
        for n in ("production", "as-tested-early", "as-tested-late"):
            self.assertIn(n, names)
            st = load(n)
            self.assertEqual(set(st.priors), set(M.PARAMS))
            self.assertTrue(all(s > 0 for _, s in st.priors.values()))
            self.assertGreater(st.mean_wait(), 0.05)

    def test_standard_library_only(self):
        """The package imports and calibrates with site-packages switched off (no numpy, no scipy)."""
        code = ("import threestate as t;d=t.Deal(spot=48,r=.04,cash=50,s_pre=40,mkt_move=1,vol_ref=.3);"
                "q=[t.make_quote(d,K,.25,K>48,p-.05,p+.05) for K,p in ((45,.6),(50,.9),(52,.35),(42,.3))];"
                "f=t.calibrate(t.load_settings('production'),d,q);print(f.calibrated)")
        out = subprocess.run([sys.executable, "-S", "-B", "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "True")


if __name__ == "__main__":
    unittest.main()
