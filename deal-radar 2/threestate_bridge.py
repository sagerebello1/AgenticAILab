"""deal-radar's three scenarios, priced by the trained three-state model from takeover-options/.

pricing.scenario_value sets its weights and volatilities by hand. This module returns the same shape (the
close, pending and break scenarios, a fair value, the plain Black-Scholes value, the closing chance the
premium implies, and the edge), but from the model in the research paper: the closing probability is solved
from the stock price, the timing and the state widths come from settings trained on 502 completed and
failed deals (2004-2018), and, given the target's option quotes, every parameter is calibrated to them.

    import threestate_bridge as tb
    out = tb.scenario_value(deal, contract)                 # same deal and contract dicts as pricing.py
    out = tb.scenario_value(deal, contract, quotes=chain)   # calibrated to the day's quotes

Standard library only. The model lives in ../takeover-options/threestate.
"""
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(_HERE), "takeover-options"))

from threestate import model as M                       # noqa: E402
from threestate.calibrate import calibrate               # noqa: E402
from threestate.settings import load as load_settings     # noqa: E402

MODEL_VERSION = "takeover-options threestate (trained three-state model)"


def _deal(deal, contract, s_pre=None, mkt_move=1.0, acq_price=None, ratio=None):
    """A model Deal from deal-radar's dicts. With no unaffected price given, deal-radar's downside is used as
    the fallback itself (the fallback shift is then held at zero)."""
    ratio = ratio or 0.0
    cash = deal["offer"] - ratio * (acq_price or 0.0) if ratio else deal["offer"]
    return M.Deal(spot=deal["spot"], r=contract["rate"], cash=cash, s_pre=s_pre or deal["downside"],
                  mkt_move=mkt_move, vol_ref=contract["vol"], q_div=deal.get("q_div", 0.0), ratio=ratio,
                  acq_price=acq_price or 0.0, acq_vol=deal.get("acq_vol", 0.0))


def scenario_value(deal, contract, quotes=None, settings="production", days_to_close=None, s_pre=None,
                   mkt_move=1.0):
    """deal:     offer, downside, spot (and optionally q_div)
    contract: kind ('call'/'put'), strike, days, rate, vol (pre-deal volatility), premium
    quotes:   optional [(strike, days, kind, bid, ask)] of the target's options on the same day
    days_to_close: optional expected days until the deal is decided; sets the model's mean wait instead of
              the trained duration law (deal-radar's own estimate)."""
    st = load_settings(settings)
    d = _deal(deal, contract, s_pre=s_pre, mkt_move=mkt_move)
    vals = M.defaults(st, d)
    if s_pre is None:
        vals["phi"] = 0.0
    if days_to_close:
        vals["lth"] = math.log(days_to_close / 365.0) - st.mu - 0.5 * st.s ** 2
    basis = "trained priors"
    if quotes:
        qs = [M.make_quote(d, K, days / 365.0, kind == "call", bid, ask) for K, days, kind, bid, ask in quotes]
        fit = calibrate(st, d, qs, x0=vals, min_quotes=1)
        vals, basis = fit.vals, "calibrated to %d quotes" % len(qs)
    T, K, call = contract["days"] / 365.0, contract["strike"], contract["kind"] == "call"
    q = M.make_quote(d, K, T, call, 0.0, 0.0)
    prices, comps = M.price_quotes(st, d, vals, [q], with_parts=True)
    c = comps[0]
    u = st.u
    close = (1 - c["psi"]) * M.black_undisc(c["m_close"], K, c["v_c"], call) + \
        c["psi"] * M.black_undisc(c["m_close"] * (1 + u), K, c["v_c"], call)
    parts = {"close": c["w_c"] * c["disc_close"] * close,
             "pending": q.disc * c["w_p"] * M.black_undisc(c["m_p"], K, c["v_p"], call),
             "break": q.disc * c["w_b"] * M.black_undisc(c["m_b"], K, c["v_b"], call)}
    fair = prices[0]
    plain = M.black(q.fwd, K, T, contract["vol"], q.disc, call)
    premium = contract.get("premium") or 0.0
    return {
        "scenarios": [
            {"key": "close", "weight": c["w_c"], "spot": c["m_close"] * (1 + c["psi"] * u),
             "value": parts["close"] / c["w_c"] if c["w_c"] > 1e-12 else 0.0},
            {"key": "pending", "weight": c["w_p"], "spot": c["m_p"],
             "value": parts["pending"] / c["w_p"] if c["w_p"] > 1e-12 else 0.0},
            {"key": "break", "weight": c["w_b"], "spot": c["m_b"],
             "value": parts["break"] / c["w_b"] if c["w_b"] > 1e-12 else 0.0},
        ],
        "fair": fair,
        "plain": plain,
        "p_close": c["p"],
        "fallback": c["F"],
        "expected_wait_days": 365.0 * c["mean_wait"],
        "implied_close": implied_close(st, d, vals, K, T, call, premium) if premium > 0 else None,
        "edge": (fair - premium) / premium if premium > 0 else None,
        "basis": basis,
        "model": MODEL_VERSION,
    }


def implied_close(st, deal, vals, K, T, call, premium, iters=80):
    """The closing probability at which the model's value equals the premium: the model's own probability
    is solved from the stock price, so this finds the stock price that would make the premium fair and
    reports the probability at that price. None when no such price lies between the fallback and the offer."""
    def at(spot):
        d = M.Deal(**dict(deal.to_dict(), spot=spot))
        return M.price_option(st, d, vals, K, T, call), M.state(st, d, vals, T)["p"]
    F = M.state(st, deal, vals, T)["F"]
    lo, hi = F * 1.0001, deal.offer * 1.05
    vlo, vhi = at(lo)[0], at(hi)[0]
    if not (min(vlo, vhi) <= premium <= max(vlo, vhi)):
        return None
    rising = vhi > vlo
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        v = at(mid)[0]
        if (v < premium) == rising:
            lo = mid
        else:
            hi = mid
    return at(0.5 * (lo + hi))[1]
