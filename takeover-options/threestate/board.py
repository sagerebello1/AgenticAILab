"""Price every pending deal in a deals file from the latest free end-of-day data and write a board.

    python3 -m threestate board --deals deals/pending.json --out board/board.json

For each deal: the target's chain on the latest date in the data, its unaffected price, the market's move
since then, its pre-deal implied volatility, its expected dividend yield and the Treasury-bill curve; the
paper's quote filters; one calibration of the three-state model with the production settings; and, for
the deal's history, the same on earlier snapshots. Input rules follow src/dataset.py of the research code.
"""
import datetime as dt
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import data as D
from .model import Deal, Quote, implied_vol, state, delta
from .calibrate import calibrate
from .settings import load as load_settings

MIN_T, MAX_T = 5 / 365.0, 2.5
MIN_MID, MAX_REL_SPREAD = 0.05, 1.0
PARITY_TOL = 0.01          # a bid more than 1% of the stock above its put-call parity bound is dropped
H_FLOOR = 0.005          # error unit: half the spread, as in the WRDS panel the settings were trained on (no floor
#                          beyond the half cent a one-cent spread gives; the 2019-2026 DoltHub sample used 2.5 cents)
# The paper priced a snapshot with fewer than three usable quotes from the priors alone. The board fits every
# snapshot, using whatever quotes there are; with none, the fit keeps the priors unless the stock price
# contradicts them (a stock above the offer's present value at the prior wait, or below the fallback), and
# then moves them only as far as the stock price requires.
MIN_FIT_QUOTES = 0


def parse(d):
    return dt.date.fromisoformat(d) if isinstance(d, str) else d


def terms_on(rec, date):
    cash, ratio = rec.get("cash") or 0.0, rec.get("stock_ratio") or 0.0
    for rev in sorted(rec.get("revisions") or [], key=lambda r: r["date"]):
        if parse(rev["date"]) <= date:
            cash = rev.get("new_cash", cash) if rev.get("new_cash") is not None else cash
            ratio = rev.get("new_ratio", ratio) if rev.get("new_ratio") is not None else ratio
    # cash and stock_ratio hold the default (or, under proration, the blended) consideration per share
    return float(cash or 0.0), float(ratio or 0.0)


def weekdays_back(d, n):
    """The date n weekdays before d (exchange holidays are absorbed by taking the last close on or before)."""
    while n:
        d -= dt.timedelta(days=1)
        n -= d.weekday() < 5
    return d


def unaffected_ref(rec):
    """The last close at least five trading days before the announcement, as in the WRDS panel the production
    settings were trained on (fresh/panel.py), or before the first public report (leak) when that came earlier.
    The 2019-2026 DoltHub sample used five calendar days; the difference is about two trading days."""
    ann = parse(rec["announced"])
    ref = weekdays_back(ann, 5)
    for k in ("unaffected_date",):
        if rec.get(k):
            ref = min(ref, parse(rec[k]))
    if rec.get("leak") and rec["leak"].get("date"):
        ref = min(ref, parse(rec["leak"]["date"]) - dt.timedelta(days=1))
    return ref


def clean_quotes(raw, deal, date, curve, annotate=None):
    """The paper's filters: expiries from 5 days to 2.5 years; out-of-the-money options only; a two-sided
    quote with a mid of at least 5 cents and a spread no wider than the mid; a mid below its no-arbitrage
    bound; and a bid no more than 1% of the stock above its put-call parity bound."""
    opp_ask = {}
    for e, K, call, bid, ask in raw:
        if ask > 0:
            opp_ask[(e, K, not call)] = ask
    out, dropped = [], dict(expiry=0, in_the_money=0, one_sided=0, too_cheap=0, too_wide=0, bound=0, parity=0)
    for e, K, call, bid, ask in raw:
        T = (parse(e) - date).days / 365.0
        reason = None
        if not (MIN_T <= T <= MAX_T):
            reason = "expiry"
        else:
            r = curve.rate(date, T)
            fwd = deal.spot * math.exp((r - deal.q_div) * T)
            disc = math.exp(-r * T)
            mid = 0.5 * (bid + ask)
            if (call and K < fwd) or (not call and K >= fwd):
                reason = "in_the_money"
            elif not (bid > 0 and ask > bid):
                reason = "one_sided"
            elif mid < MIN_MID:
                reason = "too_cheap"
            elif ask - bid > MAX_REL_SPREAD * mid:
                reason = "too_wide"
            elif mid >= (fwd if call else K) * disc:
                reason = "bound"
            else:
                oa = opp_ask.get((e, K, call))
                if oa is not None:
                    bound = deal.spot - disc * K if call else K - disc * fwd
                    if bid - (oa + bound) > PARITY_TOL * deal.spot:
                        reason = "parity"
        if annotate is not None:
            annotate.append(dict(exp=e, K=K, call=call, bid=bid, ask=ask, used=reason is None, reason=reason))
        if reason:
            dropped[reason] += 1
            continue
        out.append(Quote(K, T, call, bid, ask, fwd, disc, r, exp=e, h_floor=H_FLOOR))
    out.sort(key=lambda q: (q.T, q.K, q.call))
    return out, dropped


class Inputs:
    """Everything observable about one deal on one date, from the free data."""

    def __init__(self, rec, date, curve):
        self.rec, self.date = rec, parse(date)
        if rec.get("skip_reason"):
            raise D.DataError(rec["skip_reason"])
        sym = rec["ticker"]
        ref = unaffected_ref(rec)
        win_pre = ((ref - dt.timedelta(days=28)).isoformat(), ref.isoformat())
        win_now = ((self.date - dt.timedelta(days=5)).isoformat(), self.date.isoformat())
        px = D.closes(sym, *win_pre) + D.closes(sym, *win_now)
        spx = D.closes(D.MARKET, *win_pre) + D.closes(D.MARKET, *win_now)
        px, spx = sorted(set(px)), sorted(set(spx))
        d_now, spot = D.close_on_or_before(px, self.date, max_back=0)
        if not spot:
            raise D.DataError("%s has no close on %s" % (sym, self.date))
        d_pre, s_pre = D.close_on_or_before(px, ref, max_back=12)
        if not s_pre:
            raise D.DataError("%s has no close within 12 days before %s (unaffected date)" % (sym, ref))
        _, m_pre = D.close_on_or_before(spx, d_pre, max_back=12)
        _, m_now = D.close_on_or_before(spx, self.date, max_back=3)
        if not m_pre or not m_now:
            raise D.DataError("no S&P 500 (SPY) close near %s or %s" % (d_pre, self.date))
        vs = D.vols(sym, (ref - dt.timedelta(days=25)).isoformat(), ref.isoformat())
        iv_pre, hv_pre = D.vol_on_or_before(vs, ref - dt.timedelta(days=2), max_back=21)
        vol_ref, vol_src = (iv_pre, "pre-deal implied volatility") if iv_pre else \
            (hv_pre, "pre-deal historical volatility") if hv_pre else (None, None)
        if not vol_ref:
            rv = D.realized_vol(D.closes(sym, (ref - dt.timedelta(days=90)).isoformat(), ref.isoformat()), ref)
            vol_ref, vol_src = (rv, "realised volatility before the deal") if rv else (0.35, "default 35%")
        cash, ratio = terms_on(rec, self.date)
        if cash <= 0 and ratio <= 0:
            raise D.DataError("no offer terms in US dollars or acquirer shares (%s)" % (rec.get("notes") or "")[:80])
        acq_px, acq_vol, collar = 0.0, 0.0, rec.get("collar")
        if ratio or collar:
            a = rec.get("acquirer_ticker")
            if not a:
                raise D.DataError("a stock deal without the acquirer's ticker")
            apx = D.closes(a, (self.date - dt.timedelta(days=10)).isoformat(), self.date.isoformat())
            _, acq_px = D.close_on_or_before(apx, self.date, max_back=3)
            if not acq_px:
                raise D.DataError("no close for the acquirer %s" % a)
            av = D.vols(a, (self.date - dt.timedelta(days=20)).isoformat(), self.date.isoformat())
            iv_a, hv_a = D.vol_on_or_before(av, self.date)
            acq_vol = iv_a or hv_a or 0.3
        self.collar_regime, collar_px = None, acq_px or None
        if collar:
            # Inside the collar the stock leg is a fixed dollar amount, so it behaves as cash; outside it the
            # ratio is fixed at the collar's edge. Today's acquirer close stands in for the averaging-period price.
            if collar["low"] <= acq_px <= collar["high"]:
                cash, ratio, self.collar_regime = cash + collar["stock_value"], 0.0, "inside"
            elif acq_px < collar["low"]:
                ratio, self.collar_regime = collar["ratio_below"], "below"
            else:
                ratio, self.collar_regime = collar["ratio_above"], "above"
            if not ratio:
                acq_px, acq_vol = 0.0, 0.0
        if rec.get("q_div") is not None:
            q_div, div_src = float(rec["q_div"]), "set in the deals file"
        else:
            q_div, div_src = D.expected_yield(D.dividends(sym), self.date, spot), "latest regular dividend (research rule)"
        r0 = curve.rate(self.date, 0.25)
        self.deal = Deal(spot=spot, r=r0, cash=cash, s_pre=s_pre, mkt_move=m_now / m_pre, vol_ref=vol_ref, q_div=q_div,
                         ratio=ratio, acq_price=acq_px, acq_vol=acq_vol)
        self.meta = dict(date=self.date.isoformat(), unaffected_date=d_pre.isoformat(), unaffected_ref=ref.isoformat(),
                         vol_ref_source=vol_src, dividend_source=div_src, spy_then=m_pre, spy_now=m_now,
                         acquirer_price=acq_px or None, acquirer_vol=acq_vol or None, collar_price=collar_px,
                         collar_regime=self.collar_regime,
                         bill_curve=[[round(d / 365.0, 6), curve.rate(self.date, d / 365.0)] for d in (91, 182, 364)])
        raw = D.chain(sym, self.date.isoformat())
        self.raw_count = len(raw)
        self.raw = []
        self.quotes, self.dropped = clean_quotes(raw, self.deal, self.date, curve, annotate=self.raw)


def quote_rows(fit):
    st, deal = fit.settings, fit.deal
    rows = []
    for q, p in zip(fit.quotes, fit.prices):
        iv = lambda v: implied_vol(v, q.fwd, q.K, q.T, q.disc, q.call)
        rows.append(dict(exp=q.exp, T=round(q.T, 6), K=q.K, call=q.call, bid=q.bid, ask=q.ask, h=round(q.h, 4),
                         rate=round(q.rate, 6), model=round(p, 4), err=round((p - q.mid) / q.h, 3),
                         iv_bid=iv(q.bid), iv_ask=iv(q.ask), iv_mid=iv(q.mid), iv_model=iv(p),
                         delta=round(delta(st, deal, fit.vals, q.K, q.T, q.call, q.rate), 4)))
    return rows


def price_deal(rec, date, curve, settings, history_dates=()):
    t0 = time.time()
    inp = Inputs(rec, date, curve)
    revised = {parse(r["date"]) for r in rec.get("revisions") or [] if r.get("date")}
    hist = []
    x0 = None
    for hd in sorted(history_dates):
        if hd in revised:                       # the day terms change is never used (the WRDS rules)
            continue
        try:
            hi = Inputs(rec, hd, curve)
            hf = calibrate(settings, hi.deal, hi.quotes, x0=x0, min_quotes=MIN_FIT_QUOTES)
            x0 = hf.vals if hf.calibrated else x0
            s = hf.summary()
            hist.append(dict(date=hi.meta["date"], spot=hi.deal.spot, offer=hi.deal.offer, quotes=len(hi.quotes),
                             basis=s["basis"], p_close=s["p_close"], fallback=s["fallback"],
                             expected_wait_years=s["expected_wait_years"], mae=s["mean_abs_error_half_spreads"]))
        except Exception as exc:                # one bad history date must not drop the deal
            hist.append(dict(date=hd.isoformat() if hasattr(hd, "isoformat") else hd, error=str(exc)[:160]))
    # the research code started each day from the prior means and from the previous day's solution
    fit = calibrate(settings, inp.deal, inp.quotes, x0=x0, min_quotes=MIN_FIT_QUOTES)
    summ = fit.summary()
    wide = calibrate(settings, inp.deal, inp.quotes, x0=fit.vals, min_quotes=MIN_FIT_QUOTES, search="wide")
    ws = wide.summary()
    summ["wide"] = dict(p_close=ws["p_close"], expected_wait_years=ws["expected_wait_years"], fallback=ws["fallback"],
                        objective=ws["objective"], mean_abs_error_half_spreads=ws["mean_abs_error_half_spreads"])
    expiries = sorted({q.exp for q in inp.quotes})
    warnings = deal_warnings(rec, inp, summ)
    return dict(ticker=rec["ticker"], target=rec.get("target"), acquirer=rec.get("acquirer"),
                announced=rec.get("announced"), expected_close=rec.get("expected_close"),
                approvals=rec.get("key_approvals_remaining"), cvr=rec.get("cvr"), election=rec.get("election_or_collar"),
                special_dividend=rec.get("special_dividend"), competing=rec.get("go_shop_or_competing_bid"),
                sources=rec.get("sources", [])[:4], confidence=rec.get("confidence"), notes=rec.get("notes"),
                terms=dict(cash=inp.deal.cash, ratio=inp.deal.ratio, acquirer_ticker=rec.get("acquirer_ticker")),
                inputs=dict(inp.deal.to_dict(), offer=inp.deal.offer, stock_frac=inp.deal.stock_frac, **inp.meta),
                chain=dict(raw=inp.raw_count, clean=len(inp.quotes), dropped=inp.dropped, expiries=expiries,
                           rows=inp.raw),
                fit=summ, warnings=warnings, quotes=quote_rows(fit), history=hist, seconds=round(time.time() - t0, 2))


def deal_warnings(rec, inp, summ):
    """Plain-language cautions about one deal's reading, for the board."""
    out = []
    deal = inp.deal
    s_ex = deal.spot * math.exp(-deal.q_div * summ["expected_wait_years"])
    if summ["fallback_raw"] >= 0.95 * s_ex:
        out.append(dict(key="anchor", text="The fallback (the unaffected price moved with the S&P 500) sits within 5% of "
                        "today's price, so the model reads almost no deal premium and a closing chance near zero. For a "
                        "deal pending a long time, or a target that moves less than the market, this anchor can be too high."))
    if summ["p_raw"] >= 0.999:
        out.append(dict(key="above_pv", text="The stock trades at or above the offer's present value over the expected "
                        "wait, so the model reads the deal as certain; the market may expect an earlier close or a higher offer."))
    frac = deal.stock_frac
    if frac > 0.5:
        out.append(dict(key="stock_deal", text="%.0f%% of the offer is paid in %s shares. The settings were trained on "
                        "all-cash deals and the paper's test left out offers more than half paid in shares, so this "
                        "reading is untested." % (100 * frac, rec.get("acquirer_ticker") or "acquirer")))
    elif frac > 0:
        out.append(dict(key="stock_deal", text="%.0f%% of the offer is paid in %s shares. The settings were trained on "
                        "all-cash deals; the paper's test included offers up to half paid in shares."
                        % (100 * frac, rec.get("acquirer_ticker") or "acquirer")))
    w = summ.get("wide")
    if w and summ["objective"] is not None and w["objective"] < summ["objective"] - 0.05 and (
            abs(w["p_close"] - summ["p_close"]) > 0.15 or
            abs(w["expected_wait_years"] - summ["expected_wait_years"]) > 0.25 * max(summ["expected_wait_years"], 0.05)):
        out.append(dict(key="second_basin", text="A wider search fits these quotes better with a different reading: "
                        "closing chance %.0f%% and an expected wait of %.0f days (against %.0f%% and %.0f days here). "
                        "The paper tested the search used here."
                        % (100 * w["p_close"], 365 * w["expected_wait_years"], 100 * summ["p_close"],
                           365 * summ["expected_wait_years"])))
    if summ["basis"] != "quotes":
        out.append(dict(key="few_quotes", text="%d usable option quote%s (the paper calibrated only with three or more): "
                        "the fit leans on the stock price and the priors trained on past deals."
                        % (summ["quotes"], "" if summ["quotes"] == 1 else "s")))
    if rec.get("collar") and getattr(inp, "collar_regime", None):
        c, a = rec["collar"], rec.get("acquirer_ticker")
        out.append(dict(key="collar", text=(
            "Collar: %s closed at $%.2f, inside $%.2f-$%.2f, so the stock leg is a fixed $%.2f and is priced as cash. "
            "Near either edge the offer starts to move with %s, which the model does not capture."
            % (a, inp.meta["collar_price"], c["low"], c["high"], c["stock_value"], a)) if inp.collar_regime == "inside" else (
            "Collar: %s closed at $%.2f, %s the $%.2f-$%.2f band, so the ratio is fixed at %.4f %s shares."
            % (a, inp.meta["collar_price"], "below" if inp.collar_regime == "below" else "above", c["low"], c["high"],
               c["ratio_below"] if inp.collar_regime == "below" else c["ratio_above"], a))))
    elif rec.get("election_or_collar"):
        out.append(dict(key="election", text="Election, proration or collar: priced at the stated per-share consideration (%s)."
                        % str(rec["election_or_collar"])[:160]))
    if rec.get("model_note"):
        out.append(dict(key="note", text=str(rec["model_note"])[:300]))
    if rec.get("cvr"):
        out.append(dict(key="cvr", text="Includes a contingent value right, which the model does not price."))
    if rec.get("special_dividend"):
        out.append(dict(key="special_dividend", text="A special dividend is not modelled."))
    if rec.get("go_shop_or_competing_bid"):
        out.append(dict(key="competing", text="Competing bid or go-shop: " + str(rec["go_shop_or_competing_bid"])[:180]))
    return out


def history_dates(rec, asof, every_days=14, max_points=14):
    """Fridays (or the nearest earlier trading day the data has) every two weeks back to the announcement."""
    ann = parse(rec["announced"])
    out, d = [], parse(asof) - dt.timedelta(days=every_days)
    while d > ann + dt.timedelta(days=2) and len(out) < max_points:
        out.append(d)
        d -= dt.timedelta(days=every_days)
    return out


def snapshot_dates(rec, asof, with_history=True):
    """The pricing date and, for the history, earlier dates every two weeks, each moved back to the latest
    trading day the price data has."""
    spy = dict(D.closes(D.MARKET, (asof - dt.timedelta(days=400)).isoformat(), asof.isoformat()))
    trading = sorted(spy)

    def back(d):
        i = max(j for j, t in enumerate(trading) if t <= d) if trading and trading[0] <= d else None
        return trading[i] if i is not None else d
    return [asof] + ([back(d) for d in history_dates(rec, asof)] if with_history else [])


def prefetch_all(recs, asof, with_history=True, workers=10, extra_recs=(), extra_chains=()):
    """Every observation the board needs, with as few DoltHub requests as possible (each takes 10-20 s)."""
    every = list(recs) + list(extra_recs)
    syms = {D.MARKET} | {r["ticker"] for r in every} | {r["acquirer_ticker"] for r in every if r.get("acquirer_ticker")}
    first = min(unaffected_ref(r) for r in every) - dt.timedelta(days=95)
    D.prefetch("ohlcv", syms, first, asof, workers=workers)
    D.prefetch("volatility_history", syms, first, asof, workers=workers)
    dates = {r["ticker"]: snapshot_dates(r, asof, with_history) for r in recs}
    jobs = [(t, d.isoformat()) for t, ds in dates.items() for d in ds]
    spy = [d for d, _ in D.closes(D.MARKET, first.isoformat(), asof.isoformat())]
    for t, day in extra_chains:                # the last trading day before each resolution
        prior = [d for d in spy if d < parse(day)]
        if prior:
            jobs.append((t, prior[-1].isoformat()))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(lambda r: _try(D.dividends, r["ticker"]), every))
        for (t, d), res in zip(jobs, ex.map(lambda j: _try(D.chain, *j), jobs)):
            pass
    return dates


def _try(f, *a):
    try:
        return f(*a)
    except D.DataError as exc:
        return exc


def resolved_record(r):
    """A recently resolved deal as a deals-file record, for pricing it the day before it resolved."""
    t = r.get("terms") or {}
    return dict(ticker=r["ticker"], target=r.get("target"), acquirer=r.get("acquirer"), announced=r.get("announced"),
                unaffected_date=r.get("unaffected_date"), leak=r.get("leak"), cash=t.get("cash"),
                stock_ratio=t.get("stock_ratio"), acquirer_ticker=t.get("acquirer_ticker"))


def price_resolved(r, curve, settings):
    """What the model said on the last trading day before a deal closed or broke, and what the stock did next."""
    rec = resolved_record(r)
    res_day = parse(r["resolved_date"])
    spy = D.closes(D.MARKET, (res_day - dt.timedelta(days=10)).isoformat(), (res_day - dt.timedelta(days=1)).isoformat())
    if not spy:
        raise D.DataError("no trading day before %s" % res_day)
    before = spy[-1][0]
    inp = Inputs(rec, before, curve)
    fit = calibrate(settings, inp.deal, inp.quotes, min_quotes=MIN_FIT_QUOTES)
    s = fit.summary()
    after = D.closes(rec["ticker"], res_day.isoformat(), (res_day + dt.timedelta(days=6)).isoformat())
    return dict(ticker=r["ticker"], target=r.get("target"), acquirer=r.get("acquirer"), outcome=r.get("outcome"),
                resolved_date=r["resolved_date"], before=before.isoformat(), spot_before=inp.deal.spot, offer=inp.deal.offer,
                p_close=s["p_close"], fallback=s["fallback"], basis=s["basis"], quotes=s["quotes"],
                expected_wait_years=s["expected_wait_years"],
                after_date=after[0][0].isoformat() if after else None, spot_after=after[0][1] if after else None,
                sources=(r.get("sources") or [])[:2])


def build(deals_path, out_path, settings_name="production", workers=4, with_history=True, only=None):
    with open(deals_path) as fh:
        src = json.load(fh)
    recs = src["pending"] if isinstance(src, dict) else src
    resolved = [r for r in (src.get("recently_resolved") or []) if isinstance(src, dict)
                and r.get("announced") and r.get("resolved_date") and not only] if isinstance(src, dict) else []
    if only:
        recs = [r for r in recs if r["ticker"] in only]
    asof = parse(D.latest_date())
    settings = load_settings(settings_name)
    curve = D.BillCurve(range(min(parse(r["announced"]).year for r in recs + resolved) - 1, asof.year + 1))
    print("as of %s: %d deals, settings %s" % (asof, len(recs), settings.name), flush=True)
    t0 = time.time()
    dates = prefetch_all([r for r in recs if not r.get("skip_reason")], asof, with_history, extra_recs=[resolved_record(r) for r in resolved],
                         extra_chains=[(r["ticker"], r["resolved_date"]) for r in resolved])
    print("fetched prices, volatilities, dividends and %d chains in %.0f s" % (sum(map(len, dates.values())),
                                                                              time.time() - t0), flush=True)

    def one(rec):
        try:
            if rec.get("skip_reason"):
                raise D.DataError(rec["skip_reason"])
            hd = dates[rec["ticker"]][1:]
            res = price_deal(rec, asof, curve, settings, hd)
            print("%-6s %3d quotes  p=%.3f  F=%.2f  wait=%.0fd  mae=%s  (%.0fs)" % (
                rec["ticker"], res["chain"]["clean"], res["fit"]["p_close"], res["fit"]["fallback"],
                365 * res["fit"]["expected_wait_years"],
                "%.2f" % res["fit"]["mean_abs_error_half_spreads"] if res["fit"]["mean_abs_error_half_spreads"] is not None else "-",
                res["seconds"]), flush=True)
            return res
        except Exception as exc:                       # one deal's data problem must not stop the board
            print("%-6s skipped: %s" % (rec["ticker"], str(exc)[:200]), flush=True)
            return dict(ticker=rec["ticker"], target=rec.get("target"), acquirer=rec.get("acquirer"),
                        announced=rec.get("announced"), error=str(exc)[:300])

    def one_resolved(r):
        try:
            out = price_resolved(r, curve, settings)
            print("%-6s %s on %s: model said p=%.2f the day before" % (r["ticker"], r.get("outcome"), r["resolved_date"],
                                                                       out["p_close"]), flush=True)
            return out
        except Exception as exc:
            return dict(ticker=r["ticker"], target=r.get("target"), outcome=r.get("outcome"),
                        resolved_date=r.get("resolved_date"), error=str(exc)[:200])

    with ThreadPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(one, recs))
        done = list(ex.map(one_resolved, resolved))
    from .settings import available
    board = dict(as_of=asof.isoformat(), built=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                 settings=settings.raw, settings_all={n: load_settings(n).raw for n in available()},
                 filters=dict(min_days=5, max_years=MAX_T, min_mid=MIN_MID, max_spread_over_mid=MAX_REL_SPREAD,
                              parity_tolerance=PARITY_TOL, error_unit_floor=H_FLOOR, min_quotes_paper=3),
                 source="DoltHub post-no-preference/options and /stocks (end of day); "
                 "US Treasury daily bill rates", deals=rows, resolved=done)
    with open(out_path, "w") as fh:
        json.dump(board, fh, indent=None, separators=(",", ":"), allow_nan=False, default=lambda o: None)
    print("wrote", out_path, sum(1 for r in rows if "error" not in r), "priced,", sum(1 for r in rows if "error" in r), "skipped")
    return board
