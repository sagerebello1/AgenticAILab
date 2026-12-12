/* The three-state model for options on a takeover target, and its calibrator, in plain JavaScript.
 *
 * A line-for-line port of the Python package (threestate/model.py and threestate/calibrate.py), so the
 * web page prices and calibrates exactly as the command line does. tests/test_js_parity.py runs this file
 * under Node against the Python results.
 *
 * Works in a browser (window.ThreeState) and in Node (require('./threestate.js')).
 * Units: prices in dollars, times in years, rates continuously compounded.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.ThreeState = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const SQRT2 = Math.sqrt(2.0);
  const SQRT2PI = Math.sqrt(2.0 * Math.PI);
  const EPS = 1e-12;
  const PARAMS = ["phi", "lsb", "lth", "lsp", "lps", "lhz"];

  // erfc by W. J. Cody's rational Chebyshev approximations (SPECFUN CALERF), accurate to about 1e-16.
  const EA = [3.1611237438705656, 113.86415415105016, 377.485237685302, 3209.3775891384694, 0.18577770618460315];
  const EB = [23.601290952344122, 244.02463793444417, 1282.6165260773723, 2844.236833439171];
  const EC = [0.5641884969886701, 8.883149794388377, 66.11919063714163, 298.6351381974001, 881.952221241769,
    1712.0476126340707, 2051.0783778260716, 1230.3393547979972, 2.1531153547440383e-8];
  const ED = [15.744926110709835, 117.6939508913125, 537.1811018620099, 1621.3895745666903, 3290.7992357334597,
    4362.619090143247, 3439.3676741437216, 1230.3393548037495];
  const EP = [0.30532663496123236, 0.36034489994980445, 0.12578172611122926, 0.016083785148742275,
    6.587491615298378e-4, 0.016315387137302097];
  const EQ = [2.568520192289822, 1.8729528499234604, 0.5279051029514285, 0.06051834131244132, 0.0023352049762686918];

  function erfc(x) {
    const y = Math.abs(x);
    let res;
    if (y <= 0.46875) {
      const ysq = y > 1.11e-16 ? y * y : 0.0;
      let xnum = EA[4] * ysq, xden = ysq;
      for (let i = 0; i < 3; i++) { xnum = (xnum + EA[i]) * ysq; xden = (xden + EB[i]) * ysq; }
      return 1.0 - x * (xnum + EA[3]) / (xden + EB[3]);
    } else if (y <= 4.0) {
      let xnum = EC[8] * y, xden = y;
      for (let i = 0; i < 7; i++) { xnum = (xnum + EC[i]) * y; xden = (xden + ED[i]) * y; }
      res = (xnum + EC[7]) / (xden + ED[7]);
      const ysq = Math.trunc(y * 16.0) / 16.0, del = (y - ysq) * (y + ysq);
      res = Math.exp(-ysq * ysq) * Math.exp(-del) * res;
    } else if (y >= 26.543) {
      res = 0.0;
    } else {
      let ysq = 1.0 / (y * y);
      let xnum = EP[5] * ysq, xden = ysq;
      for (let i = 0; i < 4; i++) { xnum = (xnum + EP[i]) * ysq; xden = (xden + EQ[i]) * ysq; }
      res = ysq * (xnum + EP[4]) / (xden + EQ[4]);
      res = (0.5641895835477563 - res) / y;
      ysq = Math.trunc(y * 16.0) / 16.0;
      const del = (y - ysq) * (y + ysq);
      res = Math.exp(-ysq * ysq) * Math.exp(-del) * res;
    }
    return x < 0 ? 2.0 - res : res;
  }

  const ncdf = (x) => 0.5 * erfc(-x / SQRT2);

  function expit(x) {
    if (x >= 0) return 1.0 / (1.0 + Math.exp(-x));
    const e = Math.exp(x);
    return e / (1.0 + e);
  }

  /** Undiscounted Black price: forward m, strike K, total variance v. */
  function blackUndisc(m, K, v, call) {
    m = Math.max(m, EPS);
    const sv = Math.sqrt(Math.max(v, 1e-14));
    const d1 = (Math.log(m / K) + 0.5 * v) / sv, d2 = d1 - sv;
    return call ? m * ncdf(d1) - K * ncdf(d2) : K * ncdf(-d2) - m * ncdf(-d1);
  }

  const black = (fwd, K, T, sigma, disc, call) => disc * blackUndisc(fwd, K, Math.max(sigma, 1e-6) ** 2 * T, call);

  /** Black implied volatility by bisection; null outside the no-arbitrage band. */
  function impliedVol(price, fwd, K, T, disc, call, lo = 1e-4, hi = 6.0, iters = 60) {
    const plo = black(fwd, K, T, lo, disc, call), phi = black(fwd, K, T, hi, disc, call);
    if (!(plo + 1e-10 < price && price < phi - 1e-10)) return null;
    let a = lo, b = hi;
    for (let i = 0; i < iters; i++) {
      const mid = 0.5 * (a + b);
      if (black(fwd, K, T, mid, disc, call) > price) b = mid; else a = mid;
    }
    return 0.5 * (a + b);
  }

  class Settings {
    constructor(d) {
      this.raw = d;
      this.name = d.name || "";
      this.mu = d.timing.mu; this.s = d.timing.s;
      this.priors = {};
      for (const k of Object.keys(d.priors)) this.priors[k] = [Number(d.priors[k][0]), Number(d.priors[k][1])];
      this.prior_weight = Number(d.prior_weight);
      this.s_J = Number(d.s_J);
      this.u = Number(d.raise_size);
      this.w_close = Number(d.close_width ?? 0.004);
      this.f_cap = Number(d.fallback_cap ?? 0.98);
      this.free = d.free || PARAMS.slice();
      this.phi_slope = Number(d.phi_slope || 0.0);
    }
    priorMean(k, deal) {
      let m = this.priors[k][0];
      if (k === "phi" && this.phi_slope && deal) m += this.phi_slope * deal.logPremium;
      return m;
    }
    meanWait(lth = 0.0) { return Math.exp(this.mu + 0.5 * this.s ** 2 + lth); }
  }

  class Deal {
    constructor(o) {
      this.spot = Number(o.spot); this.r = Number(o.r); this.q_div = Number(o.q_div || 0);
      this.cash = Number(o.cash || 0); this.ratio = Number(o.ratio || 0);
      this.acq_price = Number(o.acq_price || 0); this.acq_vol = Number(o.acq_vol || 0);
      this.s_pre = Number(o.s_pre); this.mkt_move = Number(o.mkt_move ?? 1); this.vol_ref = Number(o.vol_ref);
    }
    get offer() { return this.cash + this.ratio * this.acq_price; }
    get stockFrac() { const o = this.offer; return this.ratio && o ? this.ratio * this.acq_price / o : 0.0; }
    get logPremium() { return this.offer > 0 && this.s_pre > 0 ? Math.log(this.offer / this.s_pre) : 0.0; }
    toDict() {
      return { spot: this.spot, r: this.r, q_div: this.q_div, cash: this.cash, ratio: this.ratio, acq_price: this.acq_price,
        acq_vol: this.acq_vol, s_pre: this.s_pre, mkt_move: this.mkt_move, vol_ref: this.vol_ref };
    }
  }

  class Quote {
    constructor(K, T, call, bid, ask, fwd, disc, rate, exp = null, hFloor = 0.005) {
      this.K = Number(K); this.T = Number(T); this.call = !!call;
      this.bid = Number(bid); this.ask = Number(ask);
      this.mid = 0.5 * (this.bid + this.ask);
      this.h = Math.max(0.5 * (this.ask - this.bid), hFloor);
      this.fwd = Number(fwd); this.disc = Number(disc); this.rate = Number(rate); this.exp = exp;
    }
  }

  function makeQuote(deal, K, T, call, bid, ask, rate = null, exp = null, hFloor = 0.005) {
    const r = rate === null || rate === undefined ? deal.r : rate;
    return new Quote(K, T, call, bid, ask, deal.spot * Math.exp((r - deal.q_div) * T), Math.exp(-r * T), r, exp, hFloor);
  }

  function defaults(st, deal) {
    const v = {};
    for (const k of PARAMS) v[k] = st.priorMean(k, deal);
    return v;
  }

  function components(st, deal, vals, horizons) {
    const O = deal.offer, f_s = deal.stockFrac, s_a = deal.acq_vol, S = deal.spot, r0 = deal.r;
    let F = deal.s_pre * deal.mkt_move * Math.exp(vals.phi);
    const sig_b = deal.vol_ref * Math.exp(vals.lsb);
    const sig_p = Math.exp(vals.lsp);
    const psi = expit(vals.lps);
    const m = st.meanWait(vals.lth);
    const ER = Math.max(m, 1e-4);
    const u = st.u;
    const O_eff = O * (1 + psi * u);
    const Dbar = Math.exp(-r0 * ER);
    const pv_off = O_eff * ((1 - f_s) * Dbar + f_s);
    const F_raw = F;
    F = Math.min(F, st.f_cap * pv_off);
    const S_ex = S * Math.exp(-deal.q_div * ER);
    const denom = pv_off - F;
    const p_raw = Math.abs(denom) > 1e-9 ? (S_ex - F) / denom : 1.0;
    const p = Math.min(Math.max(p_raw, 0.0), 1.0);
    const hz = st.free.includes("lhz") ? Math.exp(vals.lhz) : 0.0;
    const out = [];
    for (const [T, rT, fwd] of horizons) {
      const G = -Math.expm1(-T / m);
      let tau_c = G > 1e-9 ? m - T * Math.exp(-T / m) / Math.max(G, 1e-12) : 0.5 * T;
      tau_c = Math.min(Math.max(tau_c, 0.0), T);
      const G_b = hz ? G + (1 - G) * (1 - Math.exp(-hz * T)) : G;
      const w_c = p * G, w_b = (1 - p) * G_b, w_p = 1 - w_c - w_b;
      const grow_c = Math.exp(rT * (T - tau_c));
      const m_c = O_eff * ((1 - f_s) * grow_c + f_s * Math.exp(rT * T));
      const m_b = F * fwd / S;
      const rest = fwd - w_c * m_c - w_b * m_b;
      let m_p = w_p > 1e-9 ? rest / Math.max(w_p, 1e-9) : fwd;
      const infeasible = Math.max(0.02 * fwd - m_p, 0.0) / fwd;
      m_p = Math.max(m_p, 0.02 * fwd);
      const v_b = st.s_J ** 2 + sig_b ** 2 * T;
      const v_p = sig_p ** 2 * T;
      let v_c, m_close, disc_close;
      if (f_s > 0) {
        v_c = st.w_close ** 2 + (f_s * s_a) ** 2 * T;
        m_close = O * ((1 - f_s) + f_s * Math.exp(rT * T));
        disc_close = Math.exp(-rT * T);
      } else {
        v_c = st.w_close ** 2;
        m_close = O;
        disc_close = Math.exp(-rT * tau_c);
      }
      out.push({ T, rate: rT, fwd, G, G_b, tau_c, w_c, w_b, w_p, m_c, m_b, m_p, v_b, v_p, v_c, m_close, disc_close,
        infeasible, F, F_raw, p, p_raw, psi, sig_b, sig_p, mean_wait: m, pv_off, offer: O, stock_frac: f_s, hazard: hz });
    }
    return out;
  }

  function state(st, deal, vals, T, rate = null, fwd = null) {
    const rT = rate === null || rate === undefined ? deal.r : rate;
    const f = fwd === null || fwd === undefined ? deal.spot * Math.exp((rT - deal.q_div) * T) : fwd;
    return components(st, deal, vals, [[T, rT, f]])[0];
  }

  /** Model prices of quotes; with parts, each price split into closed / broken / pending contributions. */
  function priceQuotes(st, deal, vals, quotes, withParts = false) {
    const comps = components(st, deal, vals, quotes.map((q) => [q.T, q.rate, q.fwd]));
    const u = st.u;
    const prices = [], parts = [];
    for (let i = 0; i < quotes.length; i++) {
      const q = quotes[i], c = comps[i], K = q.K, call = q.call;
      const close = u > 0
        ? (1 - c.psi) * blackUndisc(c.m_close, K, c.v_c, call) + c.psi * blackUndisc(c.m_close * (1 + u), K, c.v_c, call)
        : blackUndisc(c.m_close, K, c.v_c, call);
      const brk = blackUndisc(c.m_b, K, c.v_b, call);
      const pend = blackUndisc(c.m_p, K, c.v_p, call);
      prices.push(c.w_c * c.disc_close * close + q.disc * (c.w_b * brk + c.w_p * pend));
      if (withParts) parts.push({ closed: c.w_c * c.disc_close * close, broken: q.disc * c.w_b * brk, pending: q.disc * c.w_p * pend });
    }
    return withParts ? { prices, comps, parts } : prices;
  }

  function priceOption(st, deal, vals, K, T, call, rate = null) {
    return priceQuotes(st, deal, vals, [makeQuote(deal, K, T, call, 0, 0, rate)])[0];
  }

  function priceParts(st, deal, vals, K, T, call, rate = null) {
    const r = priceQuotes(st, deal, vals, [makeQuote(deal, K, T, call, 0, 0, rate)], true);
    return { price: r.prices[0], parts: r.parts[0], state: r.comps[0] };
  }

  /** Hedge ratio: the closing probability is re-solved from the bumped stock price. */
  function delta(st, deal, vals, K, T, call, rate = null, bump = 0.005) {
    const up = new Deal(Object.assign(deal.toDict(), { spot: deal.spot * (1 + bump) }));
    const dn = new Deal(Object.assign(deal.toDict(), { spot: deal.spot * (1 - bump) }));
    return (priceOption(st, up, vals, K, T, call, rate) - priceOption(st, dn, vals, K, T, call, rate)) / (2 * bump * deal.spot);
  }

  function lognormalPdf(x, mean, v) {
    if (x <= 0 || v <= 0) return 0.0;
    const mu = Math.log(mean) - 0.5 * v, z = (Math.log(x) - mu) / Math.sqrt(v);
    return Math.exp(-0.5 * z * z) / (x * Math.sqrt(v) * SQRT2PI);
  }

  function distribution(st, deal, vals, T, xs, rate = null) {
    const c = state(st, deal, vals, T, rate);
    const masses = [[c.m_close, c.w_c * (1 - c.psi)]];
    if (st.u > 0) masses.push([c.m_close * (1 + st.u), c.w_c * c.psi]);
    return { state: c, broken: xs.map((x) => c.w_b * lognormalPdf(x, c.m_b, c.v_b)),
      pending: xs.map((x) => c.w_p * lognormalPdf(x, c.m_p, c.v_p)), closed: masses };
  }

  // ---------------------------------------------------------------- calibration (threestate/calibrate.py)
  const MIN_QUOTES = 3, F_SCALE = 2.0;
  const rho = (z) => 2.0 * (Math.sqrt(1.0 + z) - 1.0);

  function objective(res, f = F_SCALE) {
    let s = 0.0;
    for (const r of res) s += rho((r / f) ** 2);
    return 0.5 * f * f * s;
  }

  class Problem {
    constructor(st, deal, quotes) {
      this.st = st; this.deal = deal; this.quotes = quotes;
      this.keys = PARAMS.filter((k) => st.free.includes(k));
      this.base = defaults(st, deal);
      this.mu = this.keys.map((k) => st.priorMean(k, deal));
      this.sd = this.keys.map((k) => st.priors[k][1]);
      this.lam = Math.sqrt(st.prior_weight);
      this.lo = this.mu.map((m, i) => m - 4 * this.sd[i]);
      this.hi = this.mu.map((m, i) => m + 4 * this.sd[i]);
      this.probe = [makeQuote(deal, deal.spot, 0.25, true, 0.0, 0.0)];   // horizon for the penalties, no quotes
    }
    vals(x) {
      const v = Object.assign({}, this.base);
      this.keys.forEach((k, i) => { v[k] = x[i]; });
      return v;
    }
    residuals(x) {
      const r0 = priceQuotes(this.st, this.deal, this.vals(x), this.quotes.length ? this.quotes : this.probe, true);
      const comps = r0.comps, prices = this.quotes.length ? r0.prices : [];
      const c0 = comps[0];
      const res = prices.map((p, i) => (p - this.quotes[i].mid) / this.quotes[i].h);
      x.forEach((xi, i) => res.push(this.lam * (xi - this.mu[i]) / this.sd[i]));
      let inf = -Infinity;
      for (const c of comps) inf = Math.max(inf, c.infeasible);
      res.push(80.0 * Math.max(c0.p_raw - 1.0, 0.0), 80.0 * Math.max(-c0.p_raw, 0.0), 20.0 * inf,
        20.0 * Math.max(c0.F_raw / c0.pv_off - this.st.f_cap, 0.0));
      return res;
    }
  }

  function gauss(A, b) {
    const n = b.length;
    const M = A.map((row, i) => row.slice().concat([b[i]]));
    for (let c = 0; c < n; c++) {
      let piv = c;
      for (let r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[piv][c])) piv = r;
      if (Math.abs(M[piv][c]) < 1e-300) return null;
      const tmp = M[c]; M[c] = M[piv]; M[piv] = tmp;
      for (let r = c + 1; r < n; r++) {
        const f = M[r][c] / M[c][c];
        if (f) for (let k = c; k <= n; k++) M[r][k] -= f * M[c][k];
      }
    }
    const x = new Array(n).fill(0.0);
    for (let r = n - 1; r >= 0; r--) {
      let s = 0.0;
      for (let k = r + 1; k < n; k++) s += M[r][k] * x[k];
      x[r] = (M[r][n] - s) / M[r][r];
    }
    return x;
  }

  function minimise(fun, x0, lo, hi, f = F_SCALE, maxIter = 200, tol = 1e-12) {
    const n = x0.length;
    let x = x0.map((v, j) => Math.min(Math.max(v, lo[j] + 1e-9), hi[j] - 1e-9));
    let r = fun(x), cost = objective(r, f), muDamp = null, nfev = 1, drop = 0, dx = 0;
    for (let it = 0; it < maxIter; it++) {
      const J = [];
      for (let j = 0; j < n; j++) {
        let step = 1e-6 * Math.max(1.0, Math.abs(x[j]));
        if (x[j] + step > hi[j]) step = -step;
        const xp = x.slice(); xp[j] += step;
        const rp = fun(xp); nfev++;
        J.push(rp.map((a, i) => (a - r[i]) / step));
      }
      const w = r.map((ri) => 1.0 / Math.sqrt(1.0 + (ri / f) ** 2));
      const g = [], H = [];
      for (let a = 0; a < n; a++) {
        let s = 0.0;
        for (let i = 0; i < r.length; i++) s += J[a][i] * w[i] * r[i];
        g.push(s);
      }
      for (let a = 0; a < n; a++) {
        const row = [];
        for (let b = 0; b < n; b++) {
          let s = 0.0;
          for (let i = 0; i < r.length; i++) s += J[a][i] * w[i] * J[b][i];
          row.push(s);
        }
        H.push(row);
      }
      const free = [];
      for (let j = 0; j < n; j++) if (!((x[j] <= lo[j] + 1e-9 && g[j] > 0) || (x[j] >= hi[j] - 1e-9 && g[j] < 0))) free.push(j);
      if (!free.length || Math.max(...free.map((j) => Math.abs(g[j]))) < 1e-10) break;
      if (muDamp === null) muDamp = 1e-3 * Math.max(...free.map((j) => H[j][j]));
      let accepted = false;
      for (let t = 0; t < 40; t++) {
        const A = free.map((a) => free.map((b) => H[a][b] + (a === b ? muDamp * Math.max(H[a][a], 1e-12) : 0.0)));
        const d = gauss(A, free.map((j) => -g[j]));
        if (d === null) { muDamp *= 4.0; continue; }
        const xn = x.slice();
        free.forEach((j, k) => { xn[j] = Math.min(Math.max(x[j] + d[k], lo[j]), hi[j]); });
        const rn = fun(xn); nfev++;
        const cn = objective(rn, f);
        if (cn < cost) {
          dx = Math.max(...xn.map((a, i) => Math.abs(a - x[i])));
          drop = cost - cn;
          x = xn; r = rn; cost = cn;
          muDamp = Math.max(muDamp / 3.0, 1e-12);
          accepted = true;
          break;
        }
        muDamp *= 4.0;
      }
      if (!accepted || drop < tol * (1.0 + cost) || dx < 1e-10) break;
    }
    return [x, cost, nfev];
  }

  function nelderMead(funCost, x0, lo, hi, scale, maxEval = 600, tol = 1e-10) {
    const n = x0.length;
    const clip = (x) => x.map((v, j) => Math.min(Math.max(v, lo[j]), hi[j]));
    let pts = [clip(x0)];
    for (let j = 0; j < n; j++) {
      const p = x0.slice();
      p[j] += scale[j];
      if (p[j] > hi[j]) p[j] = x0[j] - scale[j];
      pts.push(clip(p));
    }
    let vals = pts.map(funCost), nev = pts.length;
    while (nev < maxEval) {
      const order = vals.map((v, i) => i).sort((a, b) => vals[a] - vals[b]);
      pts = order.map((i) => pts[i]); vals = order.map((i) => vals[i]);
      if (Math.abs(vals[n] - vals[0]) <= tol * (1.0 + Math.abs(vals[0]))) break;
      const cen = [];
      for (let j = 0; j < n; j++) { let s = 0.0; for (let i = 0; i < n; i++) s += pts[i][j]; cen.push(s / n); }
      const worst = pts[n];
      const refl = clip(cen.map((c, j) => c + (c - worst[j])));
      const fr = funCost(refl); nev++;
      if (fr < vals[0]) {
        const ex = clip(cen.map((c, j) => c + 2 * (c - worst[j])));
        const fe = funCost(ex); nev++;
        if (fe < fr) { pts[n] = ex; vals[n] = fe; } else { pts[n] = refl; vals[n] = fr; }
      } else if (fr < vals[n - 1]) {
        pts[n] = refl; vals[n] = fr;
      } else {
        const con = clip(cen.map((c, j) => c + 0.5 * (worst[j] - c)));
        const fc = funCost(con); nev++;
        if (fc < vals[n]) { pts[n] = con; vals[n] = fc; } else {
          for (let i = 1; i <= n; i++) {
            pts[i] = clip(pts[0].map((b, j) => b + 0.5 * (pts[i][j] - b)));
            vals[i] = funCost(pts[i]);
          }
          nev += n;
        }
      }
    }
    let bi = 0;
    for (let k = 1; k <= n; k++) if (vals[k] < vals[bi]) bi = k;
    return [pts[bi], vals[bi], nev];
  }

  function solve(pr, starts, maxEval = 600) {
    let best = null, nfev = 0;
    const fun = (x) => pr.residuals(x);
    for (const s0 of starts) {
      const [x, cost, n] = minimise(fun, s0, pr.lo, pr.hi);
      nfev += n;
      if (best === null || cost < best[1]) best = [x, cost];
    }
    const costOf = (x) => objective(pr.residuals(x));
    let [x, cost, n] = nelderMead(costOf, best[0], pr.lo, pr.hi, pr.sd.map((s) => 0.25 * s), maxEval);
    nfev += n;
    if (cost < best[1]) best = [x, cost];
    [x, cost, n] = minimise(fun, best[0], pr.lo, pr.hi);
    nfev += n;
    if (cost < best[1]) best = [x, cost];
    return [best[0], best[1], nfev];
  }

  const PRIMES = [2, 3, 5, 7, 11, 13, 17, 19];
  const N_SCAN = 96, N_SCAN_KEEP = 3, SCAN_WIDTH = 3.5;

  function halton(i, base) {
    let f = 1.0, r = 0.0;
    while (i > 0) { f /= base; r += f * (i % base); i = Math.floor(i / base); }
    return r;
  }

  function startPoints(pr) {
    const starts = [pr.mu.slice()];
    for (const [k, f] of [["lth", 1.5], ["lth", -1.5], ["phi", 1.0], ["phi", -1.0]]) {
      const j = pr.keys.indexOf(k);
      if (j >= 0) {
        const s = pr.mu.slice();
        s[j] = Math.min(Math.max(s[j] + f * pr.sd[j], pr.lo[j] + 1e-6), pr.hi[j] - 1e-6);
        starts.push(s);
      }
    }
    const scan = [];
    for (let i = 1; i <= N_SCAN; i++) {
      const x = pr.mu.map((m, j) => m + SCAN_WIDTH * pr.sd[j] * (2 * halton(i, PRIMES[j]) - 1));
      scan.push([objective(pr.residuals(x)), x]);
    }
    scan.sort((a, b) => a[0] - b[0]);
    return starts.concat(scan.slice(0, N_SCAN_KEEP).map((t) => t[1]));
  }

  /** The research code's search: the local solver from each start, keeping the better. */
  function solveLocal(pr, starts) {
    let best = null, nfev = 0;
    for (const s0 of starts) {
      const [x, cost, n] = minimise((v) => pr.residuals(v), s0, pr.lo, pr.hi);
      nfev += n;
      if (best === null || cost < best[1]) best = [x, cost];
    }
    return [best[0], best[1], nfev];
  }

  class Fit {
    constructor(st, deal, quotes, vals, cost, calibrated, nfev = 0, search = null) {
      Object.assign(this, { settings: st, deal, quotes, vals, cost, calibrated, nfev, search });
      this.prices = quotes.length ? priceQuotes(st, deal, vals, quotes) : [];
    }
    get errors() { return this.prices.map((p, i) => (p - this.quotes[i].mid) / this.quotes[i].h); }
    get meanAbsError() {
      const e = this.errors;
      return e.length ? e.reduce((s, x) => s + Math.abs(x), 0) / e.length : null;
    }
    get insideShare() {
      if (!this.quotes.length) return null;
      return this.prices.filter((p, i) => this.quotes[i].bid <= p && p <= this.quotes[i].ask).length / this.quotes.length;
    }
    get basis() {
      if (!this.calibrated) return "priors";
      return this.quotes.length >= MIN_QUOTES ? "quotes" : "stock price and priors";
    }
    summary(T = 0.25) {
      const c = state(this.settings, this.deal, this.vals, T);
      return { calibrated: this.calibrated, basis: this.basis, search: this.search, quotes: this.quotes.length, objective: this.cost,
        mean_abs_error_half_spreads: this.meanAbsError, inside_spread: this.insideShare, p_close: c.p, p_raw: c.p_raw,
        fallback: c.F, fallback_raw: c.F_raw, expected_wait_years: c.mean_wait, break_vol: c.sig_b, pending_vol: c.sig_p,
        raise_prob: c.psi, early_break_rate: c.hazard, params: Object.assign({}, this.vals) };
    }
  }

  /** search: "paper" (the research code's starts, local solver only; the estimator the paper tested) or "wide"
   *  (more starting points and a simplex polish; the same or a lower objective, not tested out of sample). */
  function calibrate(st, deal, quotes, x0 = null, minQuotes = MIN_QUOTES, search = "paper") {
    if (search !== "paper" && search !== "wide") throw new Error("search must be 'paper' or 'wide'");
    if (quotes.length < minQuotes) return new Fit(st, deal, quotes, defaults(st, deal), null, false, 0, search);
    const pr = new Problem(st, deal, quotes);
    const starts = search === "paper" ? [pr.mu.slice()] : startPoints(pr);
    if (x0) starts.push(pr.keys.map((k, i) => Math.min(Math.max(Array.isArray(x0) ? x0[i] : x0[k], pr.lo[i] + 1e-6), pr.hi[i] - 1e-6)));
    const [x, cost, nfev] = search === "paper" ? solveLocal(pr, starts) : solve(pr, starts);
    return new Fit(st, deal, quotes, pr.vals(x), cost, true, nfev, search);
  }

  // ---------------------------------------------------------------- quote filters (threestate/board.py)
  const FILTERS = { MIN_T: 5 / 365.0, MAX_T: 2.5, MIN_MID: 0.05, MAX_REL_SPREAD: 1.0, PARITY_TOL: 0.01, H_FLOOR: 0.005 };

  /** The paper's filters on a raw chain [{exp, T, K, call, bid, ask, rate}] for a deal. */
  function cleanQuotes(raw, deal) {
    const oppAsk = new Map();
    const key = (e, K, c) => e + "|" + K + "|" + (c ? 1 : 0);
    for (const q of raw) if (q.ask > 0) oppAsk.set(key(q.exp, q.K, !q.call), q.ask);
    const dropped = { expiry: 0, in_the_money: 0, one_sided: 0, too_cheap: 0, too_wide: 0, bound: 0, parity: 0 };
    const out = [];
    for (const q of raw) {
      const T = q.T, r = q.rate ?? deal.r;
      if (!(FILTERS.MIN_T <= T && T <= FILTERS.MAX_T)) { dropped.expiry++; continue; }
      const fwd = deal.spot * Math.exp((r - deal.q_div) * T), disc = Math.exp(-r * T);
      if ((q.call && q.K < fwd) || (!q.call && q.K >= fwd)) { dropped.in_the_money++; continue; }
      if (!(q.bid > 0 && q.ask > q.bid)) { dropped.one_sided++; continue; }
      const mid = 0.5 * (q.bid + q.ask);
      if (mid < FILTERS.MIN_MID) { dropped.too_cheap++; continue; }
      if (q.ask - q.bid > FILTERS.MAX_REL_SPREAD * mid) { dropped.too_wide++; continue; }
      if (mid >= (q.call ? fwd : q.K) * disc) { dropped.bound++; continue; }
      const oa = oppAsk.get(key(q.exp, q.K, q.call));
      if (oa !== undefined) {
        const bound = q.call ? deal.spot - disc * q.K : q.K - disc * fwd;
        if (q.bid - (oa + bound) > FILTERS.PARITY_TOL * deal.spot) { dropped.parity++; continue; }
      }
      out.push(new Quote(q.K, T, q.call, q.bid, q.ask, fwd, disc, r, q.exp, FILTERS.H_FLOOR));
    }
    out.sort((a, b) => a.T - b.T || a.K - b.K || (a.call - b.call));
    return { quotes: out, dropped };
  }

  return { PARAMS, erfc, ncdf, expit, blackUndisc, black, impliedVol, Settings, Deal, Quote, makeQuote, defaults,
    components, state, priceQuotes, priceOption, priceParts, delta, lognormalPdf, distribution, objective, Problem,
    minimise, nelderMead, solve, halton, startPoints, Fit, calibrate, cleanQuotes, FILTERS, MIN_QUOTES };
});
