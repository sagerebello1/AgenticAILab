"""Fitting the three-state model to one day's option quotes.

The objective is the research code's (src/models.py, MRS.calibrate): each quote's error in units of its
half-spread, the six parameters' distances from their trained priors (weighted by the square root of the
prior weight), and four penalties (closing probability above 1 or below 0, a pending state that would have
to sit below 2% of the forward, a fallback above 98% of the offer's present value). Every term goes through
the soft-L1 loss with scale 2, so a few bad quotes cannot dominate, and each parameter is bounded at four
prior scales from its prior mean.

The research code minimises it with scipy's trust-region solver, started from the prior means and, when
there is one, from the previous day's solution, keeping the better. This module minimises the same objective
with a bounded Levenberg-Marquardt on iteratively reweighted residuals, in pure Python. Two searches:

  search="paper" (the default) starts where the research code starts and runs the local solver only. On the
      40 real chains in tests/fixtures/parity.json it lands on the research code's solution on 30 and within
      a few hundredths of a prior scale on most of the rest. This is the estimator the paper tested.
  search="wide" adds a spread of starting points and a simplex polish. It reaches the same or a lower
      objective on every fixture chain, sometimes in a different basin (the timing, the fallback and the
      raised-offer chance trade off against one another). It fits the day's quotes at least as well, but its
      out-of-sample accuracy was not tested.

tests/test_model.py checks both against the research code.
"""
import math

from .model import PARAMS, price_quotes, defaults, make_quote

MIN_QUOTES = 3          # fewer clean quotes than this: the model is priced from its priors alone
F_SCALE = 2.0


def _rho(z):
    """soft-L1: rho(z) = 2 (sqrt(1 + z) - 1), z = (r / f)^2."""
    return 2.0 * (math.sqrt(1.0 + z) - 1.0)


def objective(res, f=F_SCALE):
    return 0.5 * f * f * sum(_rho((r / f) ** 2) for r in res)


class Problem:
    def __init__(self, settings, deal, quotes):
        self.st, self.deal, self.quotes = settings, deal, quotes
        self.keys = tuple(k for k in PARAMS if k in settings.free)
        self.base = defaults(settings, deal)
        self.mu = [settings.prior_mean(k, deal) for k in self.keys]
        self.sd = [settings.priors[k][1] for k in self.keys]
        self.lam = math.sqrt(settings.prior_weight)
        self.lo = [m - 4 * s for m, s in zip(self.mu, self.sd)]
        self.hi = [m + 4 * s for m, s in zip(self.mu, self.sd)]
        self.probe = [make_quote(deal, deal.spot, 0.25, True, 0.0, 0.0)]   # horizon for the penalties, no quotes

    def vals(self, x):
        v = dict(self.base)
        v.update(zip(self.keys, x))
        return v

    def residuals(self, x):
        vals = self.vals(x)
        prices, comps = price_quotes(self.st, self.deal, vals, self.quotes or self.probe, with_parts=True)
        if not self.quotes:                     # no quotes: only the priors and the stock-price penalties
            prices = []
        c0 = comps[0]
        res = [(p - q.mid) / q.h for p, q in zip(prices, self.quotes)]
        res += [self.lam * (xi - m) / s for xi, m, s in zip(x, self.mu, self.sd)]
        res += [80.0 * max(c0["p_raw"] - 1.0, 0.0), 80.0 * max(-c0["p_raw"], 0.0),
                20.0 * max(c["infeasible"] for c in comps),
                20.0 * max(c0["F_raw"] / c0["pv_off"] - self.st.f_cap, 0.0)]
        return res


def _solve(A, b):
    """Solve A x = b (small dense, symmetric positive definite after damping) by Gaussian elimination."""
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[piv][c]) < 1e-300:
            return None
        M[c], M[piv] = M[piv], M[c]
        for r in range(c + 1, n):
            f = M[r][c] / M[c][c]
            if f:
                for k in range(c, n + 1):
                    M[r][k] -= f * M[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (M[r][n] - sum(M[r][k] * x[k] for k in range(r + 1, n))) / M[r][r]
    return x


def minimise(fun, x0, lo, hi, f=F_SCALE, max_iter=200, tol=1e-12):
    """Bounded Levenberg-Marquardt on the soft-L1 objective of the residual vector fun(x)."""
    n = len(x0)
    x = [min(max(v, l + 1e-9), h - 1e-9) for v, l, h in zip(x0, lo, hi)]
    r = fun(x)
    cost = objective(r, f)
    mu_damp = None
    nfev = 1
    for it in range(max_iter):
        # Jacobian by one-sided differences, stepping away from a nearby bound
        J = []
        for j in range(n):
            step = 1e-6 * max(1.0, abs(x[j]))
            if x[j] + step > hi[j]:
                step = -step
            xp = x[:]
            xp[j] += step
            rp = fun(xp)
            nfev += 1
            J.append([(a - b) / step for a, b in zip(rp, r)])
        w = [1.0 / math.sqrt(1.0 + (ri / f) ** 2) for ri in r]           # rho'(z): the IRLS weights
        g = [sum(J[j][i] * w[i] * r[i] for i in range(len(r))) for j in range(n)]
        H = [[sum(J[a][i] * w[i] * J[b][i] for i in range(len(r))) for b in range(n)] for a in range(n)]
        # a parameter sitting on a bound and pushed outwards is held there
        free = [j for j in range(n) if not ((x[j] <= lo[j] + 1e-9 and g[j] > 0) or (x[j] >= hi[j] - 1e-9 and g[j] < 0))]
        if not free or max(abs(g[j]) for j in free) < 1e-10:
            break
        if mu_damp is None:
            mu_damp = 1e-3 * max(H[j][j] for j in free)
        accepted = False
        for _ in range(40):
            A = [[H[a][b] + (mu_damp * max(H[a][a], 1e-12) if a == b else 0.0) for b in free] for a in free]
            d = _solve(A, [-g[j] for j in free])
            if d is None:
                mu_damp *= 4.0
                continue
            xn = x[:]
            for k, j in enumerate(free):
                xn[j] = min(max(x[j] + d[k], lo[j]), hi[j])
            rn = fun(xn)
            nfev += 1
            cn = objective(rn, f)
            if cn < cost:
                dx = max(abs(a - b) for a, b in zip(xn, x))
                drop = cost - cn
                x, r, cost = xn, rn, cn
                mu_damp = max(mu_damp / 3.0, 1e-12)
                accepted = True
                break
            mu_damp *= 4.0
        if not accepted or drop < tol * (1.0 + cost) or dx < 1e-10:
            break
    return x, cost, nfev


def nelder_mead(fun_cost, x0, lo, hi, scale, max_eval=600, tol=1e-10):
    """Derivative-free polish inside the box. The objective has kinks (the closing probability is capped
    at 1 and the fallback below the offer), where a Gauss-Newton step can stall; the simplex does not."""
    n = len(x0)
    clip = lambda x: [min(max(v, l), h) for v, l, h in zip(x, lo, hi)]
    pts = [clip(x0)]
    for j in range(n):
        p = list(x0)
        p[j] += scale[j]
        if p[j] > hi[j]:
            p[j] = x0[j] - scale[j]
        pts.append(clip(p))
    vals = [fun_cost(p) for p in pts]
    nev = len(pts)
    while nev < max_eval:
        order = sorted(range(n + 1), key=lambda i: vals[i])
        pts, vals = [pts[i] for i in order], [vals[i] for i in order]
        if abs(vals[-1] - vals[0]) <= tol * (1.0 + abs(vals[0])):
            break
        cen = [sum(p[j] for p in pts[:-1]) / n for j in range(n)]
        refl = clip([c + (c - w) for c, w in zip(cen, pts[-1])])
        fr = fun_cost(refl)
        nev += 1
        if fr < vals[0]:
            exp_ = clip([c + 2 * (c - w) for c, w in zip(cen, pts[-1])])
            fe = fun_cost(exp_)
            nev += 1
            pts[-1], vals[-1] = (exp_, fe) if fe < fr else (refl, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = refl, fr
        else:
            con = clip([c + 0.5 * (w - c) for c, w in zip(cen, pts[-1])])
            fc = fun_cost(con)
            nev += 1
            if fc < vals[-1]:
                pts[-1], vals[-1] = con, fc
            else:                                   # shrink towards the best point
                for i in range(1, n + 1):
                    pts[i] = clip([b + 0.5 * (p - b) for b, p in zip(pts[0], pts[i])])
                    vals[i] = fun_cost(pts[i])
                nev += n
    i = min(range(n + 1), key=lambda k: vals[k])
    return pts[i], vals[i], nev


def solve(pr, starts, max_eval=600):
    """Levenberg-Marquardt from each start, a simplex polish of the best, and a final LM pass."""
    best, nfev = None, 0
    for s0 in starts:
        x, cost, n = minimise(pr.residuals, s0, pr.lo, pr.hi)
        nfev += n
        if best is None or cost < best[1]:
            best = (x, cost)
    cost_of = lambda x: objective(pr.residuals(x))
    x, cost, n = nelder_mead(cost_of, best[0], pr.lo, pr.hi, [0.25 * s for s in pr.sd], max_eval=max_eval)
    nfev += n
    if cost < best[1]:
        best = (x, cost)
    x, cost, n = minimise(pr.residuals, best[0], pr.lo, pr.hi)
    nfev += n
    if cost < best[1]:
        best = (x, cost)
    return best[0], best[1], nfev


PRIMES = (2, 3, 5, 7, 11, 13, 17, 19)
N_SCAN, N_SCAN_KEEP, SCAN_WIDTH = 96, 3, 3.5


def halton(i, base):
    f, r = 1.0, 0.0
    while i > 0:
        f /= base
        r += f * (i % base)
        i //= base
    return r


def start_points(pr):
    """The prior means; the prior means with the timing scale or the fallback moved; and the best few of a
    fixed, evenly spread (Halton) set of points within 2.5 prior scales. The objective can have more than
    one basin (timing, fallback and raised-offer chance trade off against one another)."""
    starts = [list(pr.mu)]
    for k, f in (("lth", 1.5), ("lth", -1.5), ("phi", 1.0), ("phi", -1.0)):
        if k in pr.keys:
            j = pr.keys.index(k)
            s = list(pr.mu)
            s[j] = min(max(s[j] + f * pr.sd[j], pr.lo[j] + 1e-6), pr.hi[j] - 1e-6)
            starts.append(s)
    scan = []
    for i in range(1, N_SCAN + 1):
        x = [m + SCAN_WIDTH * s * (2 * halton(i, PRIMES[j]) - 1) for j, (m, s) in enumerate(zip(pr.mu, pr.sd))]
        scan.append((objective(pr.residuals(x)), x))
    scan.sort(key=lambda t: t[0])
    return starts + [x for _, x in scan[:N_SCAN_KEEP]]


class Fit:
    """A calibration: the parameters, the closing probability and timing they imply, and the fit error."""

    def __init__(self, settings, deal, quotes, vals, cost, calibrated, nfev=0, search=None):
        self.settings, self.deal, self.quotes = settings, deal, quotes
        self.vals, self.cost, self.calibrated, self.nfev, self.search = vals, cost, calibrated, nfev, search
        self.prices = price_quotes(settings, deal, vals, quotes) if quotes else []

    @property
    def errors(self):
        """Each quote's error in half-spreads (model minus mid)."""
        return [(p - q.mid) / q.h for p, q in zip(self.prices, self.quotes)]

    @property
    def mean_abs_error(self):
        e = self.errors
        return sum(abs(x) for x in e) / len(e) if e else None

    @property
    def inside_share(self):
        """Share of quotes whose model price lies between the bid and the ask."""
        if not self.quotes:
            return None
        return sum(1 for p, q in zip(self.prices, self.quotes) if q.bid <= p <= q.ask) / len(self.quotes)

    @property
    def basis(self):
        if not self.calibrated:
            return "priors"
        return "quotes" if len(self.quotes) >= MIN_QUOTES else "stock price and priors"

    def summary(self, T=0.25):
        from .model import state
        c = state(self.settings, self.deal, self.vals, T)
        return dict(calibrated=self.calibrated, basis=self.basis, search=self.search, quotes=len(self.quotes), objective=self.cost,
                    mean_abs_error_half_spreads=self.mean_abs_error, inside_spread=self.inside_share,
                    p_close=c["p"], p_raw=c["p_raw"], fallback=c["F"], fallback_raw=c["F_raw"],
                    expected_wait_years=c["mean_wait"], break_vol=c["sig_b"], pending_vol=c["sig_p"],
                    raise_prob=c["psi"], early_break_rate=c["hazard"], params=dict(self.vals))


def solve_local(pr, starts):
    """The research code's search: the local solver from each start, keeping the better."""
    best, nfev = None, 0
    for s0 in starts:
        x, cost, n = minimise(pr.residuals, s0, pr.lo, pr.hi)
        nfev += n
        if best is None or cost < best[1]:
            best = (x, cost)
    return best[0], best[1], nfev


def calibrate(settings, deal, quotes, x0=None, min_quotes=MIN_QUOTES, search="paper"):
    """Fit the model to quotes. With fewer than min_quotes (the paper's rule is three), the parameters stay at
    their priors (the model still prices every strike, from the deal terms and the stock price alone). With
    min_quotes=0, every snapshot is fitted: with no quotes, the objective is the priors and the penalties, so
    the parameters move only if the stock price contradicts the priors. x0, a previous solution (a dict or a
    list in PARAMS order), is a second starting point. search is "paper" or "wide" (see the module notes)."""
    if search not in ("paper", "wide"):
        raise ValueError("search must be 'paper' or 'wide'")
    if len(quotes) < min_quotes:
        return Fit(settings, deal, quotes, defaults(settings, deal), None, False, search=search)
    pr = Problem(settings, deal, quotes)
    starts = [list(pr.mu)] if search == "paper" else start_points(pr)
    if x0 is not None:
        starts.append([min(max(x0[k] if isinstance(x0, dict) else x0[i], l + 1e-6), h - 1e-6)
                       for i, (k, l, h) in enumerate(zip(pr.keys, pr.lo, pr.hi))])
    x, cost, nfev = solve_local(pr, starts) if search == "paper" else solve(pr, starts)
    return Fit(settings, deal, quotes, pr.vals(x), cost, True, nfev, search=search)
