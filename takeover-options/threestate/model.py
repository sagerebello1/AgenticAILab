"""The three-state model for options on the target of a pending takeover.

At an option's expiry the target's stock is in one of three states:

    closed   the deal has completed: the holder receives the offer (with a small chance of a raised
             offer), paid on the closing date;
    broken   the deal has failed: the stock trades around a fallback price F that moves with the
             market, lognormal with a break volatility, plus a spread in the size of the fall;
    pending  the deal is still undecided: the stock trades in a narrow band near today's price,
             centred so the stock's forward price is matched exactly.

The weights come from when the deal is decided and how it ends. The deal is decided at a constant rate
whose mean wait m is learned from past deals (and scaled by a fitted factor), with a separate constant
rate for early breaks. The probability that the deal closes, p, is never a free parameter: it is solved
from the stock price, so the model always agrees with the stock market.

Everything here is the research implementation of the paper (src/models.py MRS with the constant-rate
timing of src/robustness.py MRSHazard), rewritten with the standard library only, so it runs anywhere
Python 3.8+ does. tests/test_parity.py checks it against the research code.

Units: prices in dollars, times in years, rates continuously compounded.
"""
import math

SQRT2 = math.sqrt(2.0)
SQRT2PI = math.sqrt(2.0 * math.pi)
EPS = 1e-12
PARAMS = ("phi", "lsb", "lth", "lsp", "lps", "lhz")
PARAM_LABELS = {
    "phi": "fallback shift (log of fallback over unaffected price moved with the market)",
    "lsb": "log of break volatility over pre-deal volatility",
    "lth": "log scale on the expected wait until the deal is decided",
    "lsp": "log of pending-state volatility",
    "lps": "logit of the chance of a raised offer",
    "lhz": "log of the early-break rate per year",
}


def ncdf(x):
    return 0.5 * math.erfc(-x / SQRT2)


def expit(x):
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    e = math.exp(x)
    return e / (1.0 + e)


def black_undisc(m, K, v, call):
    """Undiscounted Black price of a call or put: forward m, strike K, total variance v."""
    m = max(m, EPS)
    sv = math.sqrt(max(v, 1e-14))
    d1 = (math.log(m / K) + 0.5 * v) / sv
    d2 = d1 - sv
    if call:
        return m * ncdf(d1) - K * ncdf(d2)
    return K * ncdf(-d2) - m * ncdf(-d1)


def black(fwd, K, T, sigma, disc, call):
    return disc * black_undisc(fwd, K, max(sigma, 1e-6) ** 2 * T, call)


def implied_vol(price, fwd, K, T, disc, call, lo=1e-4, hi=6.0, iters=60):
    """Black implied volatility by bisection; None when the price is outside the no-arbitrage band."""
    plo, phi_ = black(fwd, K, T, lo, disc, call), black(fwd, K, T, hi, disc, call)
    if not (plo + 1e-10 < price < phi_ - 1e-10):
        return None
    a, b = lo, hi
    for _ in range(iters):
        mid = 0.5 * (a + b)
        if black(fwd, K, T, mid, disc, call) > price:
            b = mid
        else:
            a = mid
    return 0.5 * (a + b)


class Settings:
    """Trained settings: the timing law, the priors on the six parameters and the fixed constants."""

    def __init__(self, d):
        self.raw = d
        self.name = d.get("name", "")
        self.mu, self.s = d["timing"]["mu"], d["timing"]["s"]
        self.priors = {k: (float(v[0]), float(v[1])) for k, v in d["priors"].items()}
        self.prior_weight = float(d["prior_weight"])
        self.s_J = float(d["s_J"])
        self.u = float(d["raise_size"])
        self.w_close = float(d.get("close_width", 0.004))
        self.f_cap = float(d.get("fallback_cap", 0.98))
        self.free = tuple(d.get("free", PARAMS))
        self.phi_slope = float(d.get("phi_slope", 0.0))

    def prior_mean(self, k, deal=None):
        m = self.priors[k][0]
        if k == "phi" and self.phi_slope and deal is not None:
            m += self.phi_slope * deal.log_premium
        return m

    def mean_wait(self, lth=0.0):
        """Expected time until the deal is decided, in years, at timing scale lth."""
        return math.exp(self.mu + 0.5 * self.s ** 2 + lth)


class Deal:
    """What is observable about a deal on one day.

    spot      target's stock price
    r         three-month Treasury-bill rate, continuously compounded
    q_div     expected dividend yield while pending (often 0: targets usually stop paying)
    cash      cash per share in the offer
    ratio     acquirer shares per target share (0 for an all-cash offer)
    acq_price acquirer's share price (needed when ratio > 0)
    acq_vol   acquirer's volatility (needed when ratio > 0)
    s_pre     the unaffected price: the target's close before the deal was first reported
    mkt_move  the market's level today over its level on the unaffected date (SPY)
    vol_ref   the target's implied volatility before the deal (30-day), the scale of the break state
    """

    def __init__(self, spot, r, cash, s_pre, mkt_move, vol_ref, q_div=0.0, ratio=0.0, acq_price=0.0, acq_vol=0.0):
        self.spot, self.r, self.q_div = float(spot), float(r), float(q_div)
        self.cash, self.ratio = float(cash), float(ratio or 0.0)
        self.acq_price, self.acq_vol = float(acq_price or 0.0), float(acq_vol or 0.0)
        self.s_pre, self.mkt_move, self.vol_ref = float(s_pre), float(mkt_move), float(vol_ref)

    @property
    def offer(self):
        return self.cash + self.ratio * self.acq_price

    @property
    def stock_frac(self):
        o = self.offer
        return self.ratio * self.acq_price / o if self.ratio and o else 0.0

    @property
    def log_premium(self):
        return math.log(self.offer / self.s_pre) if self.offer > 0 and self.s_pre > 0 else 0.0

    def to_dict(self):
        return dict(spot=self.spot, r=self.r, q_div=self.q_div, cash=self.cash, ratio=self.ratio,
                    acq_price=self.acq_price, acq_vol=self.acq_vol, s_pre=self.s_pre, mkt_move=self.mkt_move,
                    vol_ref=self.vol_ref)


class Quote:
    """One option quote. h is the error unit: half the bid-ask spread (prices are in cents, so at least half a cent).
    fwd, disc and rate are the stock's forward, the discount factor and the rate to expiry."""
    __slots__ = ("K", "T", "call", "bid", "ask", "mid", "h", "fwd", "disc", "rate", "exp")

    def __init__(self, K, T, call, bid, ask, fwd, disc, rate, exp=None, h_floor=0.005):
        self.K, self.T, self.call = float(K), float(T), bool(call)
        self.bid, self.ask = float(bid), float(ask)
        self.mid = 0.5 * (self.bid + self.ask)
        self.h = max(0.5 * (self.ask - self.bid), h_floor)
        self.fwd, self.disc, self.rate, self.exp = float(fwd), float(disc), float(rate), exp


def make_quote(deal, K, T, call, bid, ask, rate=None, exp=None, h_floor=0.005):
    """A quote with the forward and discount factor built from the deal's spot, rate and dividend yield."""
    r = deal.r if rate is None else rate
    return Quote(K, T, call, bid, ask, deal.spot * math.exp((r - deal.q_div) * T), math.exp(-r * T), r, exp, h_floor)


def defaults(settings, deal=None):
    return {k: settings.prior_mean(k, deal) for k in PARAMS}


def state(settings, deal, vals, T, rate=None, fwd=None):
    """The model's breakdown at one horizon T: weights of the three states, their centres and spreads."""
    r_T = deal.r if rate is None else rate
    fwd = deal.spot * math.exp((r_T - deal.q_div) * T) if fwd is None else fwd
    return _components(settings, deal, vals, [(T, r_T, fwd)])[0]


def _components(settings, deal, vals, horizons):
    """Shared terms and, per horizon (T, rate to T, forward to T), the three states."""
    O, f_s, s_a = deal.offer, deal.stock_frac, deal.acq_vol
    S, r0 = deal.spot, deal.r
    F = deal.s_pre * deal.mkt_move * math.exp(vals["phi"])
    sig_b = deal.vol_ref * math.exp(vals["lsb"])
    sig_p = math.exp(vals["lsp"])
    psi = expit(vals["lps"])
    m = settings.mean_wait(vals["lth"])
    ER = max(m, 1e-4)
    u = settings.u
    O_eff = O * (1 + psi * u)
    Dbar = math.exp(-r0 * ER)
    pv_off = O_eff * ((1 - f_s) * Dbar + f_s)
    F_raw = F
    F = min(F, settings.f_cap * pv_off)
    S_ex = S * math.exp(-deal.q_div * ER)
    denom = pv_off - F
    p_raw = (S_ex - F) / denom if abs(denom) > 1e-9 else 1.0
    p = min(max(p_raw, 0.0), 1.0)
    hz = math.exp(vals["lhz"]) if "lhz" in settings.free else 0.0
    out = []
    for T, rT, fwd in horizons:
        G = -math.expm1(-T / m)
        tau_c = m - T * math.exp(-T / m) / max(G, 1e-12) if G > 1e-9 else 0.5 * T
        tau_c = min(max(tau_c, 0.0), T)
        G_b = G + (1 - G) * (1 - math.exp(-hz * T)) if hz else G
        w_c = p * G
        w_b = (1 - p) * G_b
        w_p = 1 - w_c - w_b
        grow_c = math.exp(rT * (T - tau_c))
        m_c = O_eff * ((1 - f_s) * grow_c + f_s * math.exp(rT * T))
        m_b = F * fwd / S
        rest = fwd - w_c * m_c - w_b * m_b
        m_p = rest / max(w_p, 1e-9) if w_p > 1e-9 else fwd
        infeasible = max(0.02 * fwd - m_p, 0.0) / fwd
        m_p = max(m_p, 0.02 * fwd)
        v_b = settings.s_J ** 2 + sig_b ** 2 * T
        v_p = sig_p ** 2 * T
        if f_s > 0:          # the adjusted option delivers cash plus shares at expiry
            v_c = settings.w_close ** 2 + (f_s * s_a) ** 2 * T
            m_close = O * ((1 - f_s) + f_s * math.exp(rT * T))
            disc_close = math.exp(-rT * T)
        else:                # all cash: the option is settled at the closing date
            v_c = settings.w_close ** 2
            m_close = O
            disc_close = math.exp(-rT * tau_c)
        out.append(dict(T=T, rate=rT, fwd=fwd, G=G, G_b=G_b, tau_c=tau_c, w_c=w_c, w_b=w_b, w_p=w_p,
                        m_c=m_c, m_b=m_b, m_p=m_p, v_b=v_b, v_p=v_p, v_c=v_c, m_close=m_close,
                        disc_close=disc_close, infeasible=infeasible,
                        F=F, F_raw=F_raw, p=p, p_raw=p_raw, psi=psi, sig_b=sig_b, sig_p=sig_p, mean_wait=m,
                        pv_off=pv_off, offer=O, stock_frac=f_s, hazard=hz))
    return out


def price_quotes(settings, deal, vals, quotes, with_parts=False):
    """Model prices of a list of quotes (Quote objects). With with_parts, also each quote's breakdown."""
    hz = [(q.T, q.rate, q.fwd) for q in quotes]
    comps = _components(settings, deal, vals, hz)
    u = settings.u
    prices = []
    for q, c in zip(quotes, comps):
        K, call = q.K, q.call
        if u > 0:
            close = (1 - c["psi"]) * black_undisc(c["m_close"], K, c["v_c"], call) + \
                c["psi"] * black_undisc(c["m_close"] * (1 + u), K, c["v_c"], call)
        else:
            close = black_undisc(c["m_close"], K, c["v_c"], call)
        brk = black_undisc(c["m_b"], K, c["v_b"], call)
        pend = black_undisc(c["m_p"], K, c["v_p"], call)
        prices.append(c["w_c"] * c["disc_close"] * close + q.disc * (c["w_b"] * brk + c["w_p"] * pend))
    return (prices, comps) if with_parts else prices


def price_option(settings, deal, vals, K, T, call, rate=None):
    """Model price of one option on the deal's target."""
    q = make_quote(deal, K, T, call, 0.0, 0.0, rate)
    return price_quotes(settings, deal, vals, [q])[0]


def delta(settings, deal, vals, K, T, call, rate=None, bump=0.005):
    """Sensitivity of the option to the stock price, with the closing probability re-solved from the
    bumped price (the other parameters held): the hedge ratio a merger arbitrageur needs."""
    up = Deal(**dict(deal.to_dict(), spot=deal.spot * (1 + bump)))
    dn = Deal(**dict(deal.to_dict(), spot=deal.spot * (1 - bump)))
    return (price_option(settings, up, vals, K, T, call, rate) - price_option(settings, dn, vals, K, T, call, rate)) \
        / (2 * bump * deal.spot)


def lognormal_pdf(x, mean, v):
    """Density at x of a lognormal with the given mean and total log-variance v."""
    if x <= 0 or v <= 0:
        return 0.0
    mu = math.log(mean) - 0.5 * v
    z = (math.log(x) - mu) / math.sqrt(v)
    return math.exp(-0.5 * z * z) / (x * math.sqrt(v) * SQRT2PI)


def distribution(settings, deal, vals, T, xs, rate=None):
    """The model's distribution of the stock price at horizon T on the grid xs: the density of the broken
    and pending states (each scaled by its weight) and the probability masses of the closed state."""
    c = state(settings, deal, vals, T, rate)
    broken = [c["w_b"] * lognormal_pdf(x, c["m_b"], c["v_b"]) for x in xs]
    pending = [c["w_p"] * lognormal_pdf(x, c["m_p"], c["v_p"]) for x in xs]
    masses = [(c["m_close"], c["w_c"] * (1 - c["psi"]))]
    if settings.u > 0:
        masses.append((c["m_close"] * (1 + settings.u), c["w_c"] * c["psi"]))
    return dict(state=c, broken=broken, pending=pending, closed=masses)
