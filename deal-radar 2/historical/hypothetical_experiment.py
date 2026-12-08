"""Hypothetical put experiment on deals that already have terms and a price history.

Every contract is hypothetical. No bid, ask, or midpoint is created. The
close probability, the pending-stock probability, the downside, and the
days to the expected close are experiment settings. A missing Treasury
yield stays missing.
"""
import statistics
from datetime import date, timedelta

import model_comparison
from historical.option_backtest import VERIFIED
from historical.research_prepare import realized_volatility
from historical.treasury_yields import rate_for

STRIKE_FRACTIONS = (0.80, 0.90, 1.00)
HORIZONS = (30, 60, 90)
BASE_P_CLOSE = 0.70
BASE_P_PENDING = 0.60
BASE_DAYS_TO_CLOSE = 180
P_CLOSE_GRID = (0.20, 0.40, 0.60, 0.80, 0.95)
P_PENDING_GRID = (0.20, 0.40, 0.60, 0.80, 0.95)
DOWNSIDE_FACTORS = (0.70, 0.85, 1.00, 1.15)
OFFER_FACTORS = (0.90, 1.00, 1.10)
DAYS_TO_CLOSE_GRID = (60, 120, 180, 360)
BINOMIAL_STEPS = 100
VOL_WINDOW = 20
CLAIM = "Theoretical comparison of hypothetical puts. This is not a historical market-price backtest."


def _day(value):
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _usable(row):
    kind = row["consideration"]
    offer = _num(row["offer_price"])
    ratio = _num(row["exchange_ratio"])
    if kind == "cash" and offer is not None and offer > 0:
        return True
    if kind == "stock" and ratio is not None and ratio > 0:
        return True
    if kind == "mixed" and offer is not None and offer > 0 and ratio is not None and ratio > 0:
        return True
    return False


def _where():
    return VERIFIED.replace("role=", "t.role=").replace("is_amendment", "t.is_amendment").replace("duplicate_of", "t.duplicate_of")


def select_deals(conn):
    """The same skeleton the availability count uses. Does not write."""
    deals = conn.execute(
        """SELECT t.adsh, t.target_name, t.target_ticker, t.acquirer_ticker, t.announcement_date,
                  t.consideration, t.offer_price, t.exchange_ratio,
                  o.outcome, o.outcome_date, o.price_before, o.price_before_date
           FROM historical_ma_transactions t
           LEFT JOIN historical_deal_outcomes o ON o.adsh = t.adsh
           WHERE %s
           ORDER BY t.announcement_date, t.adsh""" % _where()
    ).fetchall()
    grouped = {}
    for row in conn.execute(
        """SELECT ticker, bar_date, close FROM historical_stock_prices
           WHERE close IS NOT NULL AND close > 0 ORDER BY ticker, bar_date"""
    ):
        day = _day(row["bar_date"])
        if day is None:
            continue
        series = grouped.setdefault(row["ticker"], [])
        if series and series[-1][0] == day:
            continue
        series.append((day, row["close"]))
    chosen = []
    for row in deals:
        if not _usable(row):
            continue
        announced = _day(row["announcement_date"])
        series = grouped.get(row["target_ticker"]) or []
        later = [(day, close) for day, close in series if announced is not None and day > announced]
        if not later:
            continue
        valuation, spot = later[0]
        prior = [close for day, close in series if day < valuation]
        if len(prior) < VOL_WINDOW + 1:
            continue
        chosen.append({
            "adsh": row["adsh"],
            "target_name": row["target_name"],
            "target_ticker": row["target_ticker"],
            "acquirer_ticker": row["acquirer_ticker"],
            "announcement_date": announced.isoformat(),
            "valuation_date": valuation.isoformat(),
            "spot": spot,
            "prior_closes": prior,
            "consideration": row["consideration"],
            "offer_price": _num(row["offer_price"]),
            "exchange_ratio": _num(row["exchange_ratio"]),
            "outcome": row["outcome"],
            "outcome_date": row["outcome_date"],
            "price_before": _num(row["price_before"]),
            "price_before_date": row["price_before_date"],
        })
    return chosen


def _notes(deal, rate):
    notes = []
    if deal["consideration"] == "stock":
        notes.append("No acquirer price is stored, so the stock ratio has no dollar value and DealRadar is not priced.")
    if deal["consideration"] == "cash" and deal["offer_price"] is not None and deal["offer_price"] < deal["spot"]:
        notes.append("The stored cash figure is below the valuation-date close.")
    if deal["spot"] > 1000 or (deal["price_before"] or 0) > 1000:
        notes.append("The stored stock price is above 1000. The series may be on a pre-split scale.")
    if deal["price_before"] is None or deal["price_before"] <= 0:
        notes.append("No pre-announcement close is stored, so the experiment has no downside.")
    if rate["status"] != "treasury":
        notes.append(rate["source"])
    return notes


def build_contracts(deals, yield_rows):
    """One hypothetical put per deal, strike fraction, and horizon."""
    contracts = []
    for deal in deals:
        volatility = realized_volatility(deal["prior_closes"], VOL_WINDOW)
        for fraction in STRIKE_FRACTIONS:
            for horizon in HORIZONS:
                rate = rate_for(yield_rows, deal["valuation_date"], horizon)
                valuation = _day(deal["valuation_date"])
                expiration = valuation + timedelta(days=horizon)
                notes = _notes(deal, rate)
                contracts.append({
                    "contract_id": "%s-put-%d-%d" % (deal["adsh"], int(fraction * 100), horizon),
                    "origin": "hypothetical",
                    "adsh": deal["adsh"],
                    "target_name": deal["target_name"],
                    "target_ticker": deal["target_ticker"],
                    "announcement_date": deal["announcement_date"],
                    "valuation_date": deal["valuation_date"],
                    "outcome_not_used": deal["outcome"],
                    "outcome_date_not_used": deal["outcome_date"],
                    "kind": "put",
                    "underlying_price": deal["spot"],
                    "spot_source": "historical_stock_prices close on the first stored session after the announcement",
                    "strike": deal["spot"] * fraction,
                    "strike_rule": "%d percent of the valuation-date close" % int(fraction * 100),
                    "expiration": expiration.isoformat(),
                    "days": horizon,
                    "volatility": volatility,
                    "volatility_basis": "realized-close-to-close-%d" % VOL_WINDOW,
                    "volatility_window": VOL_WINDOW,
                    "rate": rate["rate"],
                    "rate_status": rate["status"],
                    "rate_date": rate["rate_date"],
                    "rate_source": rate["source"],
                    "consideration": deal["consideration"],
                    "consideration_per_share": deal["offer_price"] if deal["consideration"] == "cash" else None,
                    "exchange_ratio": deal["exchange_ratio"] if deal["consideration"] != "cash" else None,
                    "acquirer_price": None,
                    "acquirer_price_source": "not stored",
                    "downside": deal["price_before"] if deal["price_before"] and deal["price_before"] > 0 else None,
                    "downside_source": "experiment assumption: historical_deal_outcomes.price_before on %s, the last stored close before the announcement. Not a break price from the filing." % (deal["price_before_date"] or "an unknown date"),
                    "days_to_close": BASE_DAYS_TO_CLOSE,
                    "days_to_close_source": "experiment assumption: 180 calendar days. Not the later outcome date.",
                    "p_close": BASE_P_CLOSE,
                    "p_close_source": "experiment setting 0.70. Not a filing estimate and not a trained probability.",
                    "p_pending": BASE_P_PENDING,
                    "p_pending_source": "experiment setting 0.60. This blends the pending stock. It is not the pending-scenario weight.",
                    "bid": None,
                    "ask": None,
                    "midpoint": None,
                    "notes": " ".join(notes),
                })
    return contracts


def _assumptions(contract, **over):
    assumptions = {
        "kind": "put",
        "spot": contract["underlying_price"],
        "strike": contract["strike"],
        "days": contract["days"],
        "rate": contract["rate"],
        "volatility": contract["volatility"],
        "downside": contract["downside"],
        "days_to_close": contract["days_to_close"],
        "p_close": contract["p_close"],
        "p_pending": contract["p_pending"],
        "consideration": contract["consideration"],
        "acquisition_price": contract["consideration_per_share"],
        "cash_amount": contract["consideration_per_share"],
        "exchange_ratio": contract["exchange_ratio"],
        "acquirer_price": contract["acquirer_price"],
        "sources": {
            "spot": contract["spot_source"],
            "volatility": contract["volatility_basis"],
            "rate": contract["rate_source"],
            "downside": contract["downside_source"],
            "days_to_close": contract["days_to_close_source"],
            "p_close": contract["p_close_source"],
            "p_pending": contract["p_pending_source"],
        },
    }
    assumptions.update(over)
    return assumptions


def _weights(priced):
    weights = (priced.get("deal_radar") or {}).get("weights") or {}
    if not weights:
        return None, None, None, None
    return weights.get("close"), weights.get("fail"), weights.get("pending"), weights.get("sum")


def price_contracts(contracts, steps=BINOMIAL_STEPS):
    rows = []
    for contract in contracts:
        reasons = []
        if contract["rate"] is None:
            reasons.append("The risk-free rate is missing.")
        if contract["volatility"] is None:
            reasons.append("Realized volatility is missing.")
        if contract["downside"] is None:
            reasons.append("The experiment downside is missing.")
        priced = None
        if not reasons or contract["rate"] is not None:
            priced = model_comparison.compare_all(_assumptions(contract), steps=steps, exercise="european")
            american = None
            if priced["black_scholes"]["value"] is not None:
                american = model_comparison.compare_all(_assumptions(contract), steps=steps, exercise="american")
        else:
            american = None
        deal = None if priced is None else priced["deal_radar"]["value"]
        plain = None if priced is None else priced["black_scholes"]["value"]
        tree = None if priced is None else priced["binomial"]["value"]
        american_value = None if american is None else american["binomial"]["value"]
        close_w, fail_w, pending_w, weight_sum = (None, None, None, None) if priced is None else _weights(priced)
        if priced is not None and deal is None:
            reasons.extend(priced["missing"])
        status = "priced" if plain is not None and tree is not None else "excluded"
        rows.append({
            "contract_id": contract["contract_id"],
            "target_ticker": contract["target_ticker"],
            "consideration": contract["consideration"],
            "days": contract["days"],
            "strike_rule": contract["strike_rule"],
            "status": status,
            "deal_radar": deal,
            "black_scholes": plain,
            "binomial_european": tree,
            "binomial_american": american_value,
            "deal_radar_minus_black_scholes": None if deal is None or plain is None else deal - plain,
            "deal_radar_minus_binomial": None if deal is None or tree is None else deal - tree,
            "black_scholes_minus_binomial": None if plain is None or tree is None else plain - tree,
            "weight_close": close_w,
            "weight_fail": fail_w,
            "weight_pending": pending_w,
            "weight_sum": weight_sum,
            "reasons": "; ".join(dict.fromkeys(reasons)),
            "claim": CLAIM,
        })
    return rows


def _one(contract, name, value, steps):
    over = {name: value}
    if name == "consideration_per_share":
        over = {"acquisition_price": value, "cash_amount": value}
    priced = model_comparison.compare_all(_assumptions(contract, **over), steps=steps, exercise="european")
    close_w, fail_w, pending_w, weight_sum = _weights(priced)
    return {
        "contract_id": contract["contract_id"],
        "target_ticker": contract["target_ticker"],
        "assumption": name,
        "assumption_value": value,
        "assumption_role": "experiment setting",
        "weight_close": close_w,
        "weight_fail": fail_w,
        "weight_pending": pending_w,
        "weight_sum": weight_sum,
        "deal_radar": priced["deal_radar"]["value"],
        "black_scholes": priced["black_scholes"]["value"],
        "binomial_european": priced["binomial"]["value"],
        "deal_radar_minus_black_scholes": None if priced["deal_radar"]["value"] is None or priced["black_scholes"]["value"] is None else priced["deal_radar"]["value"] - priced["black_scholes"]["value"],
    }


def sensitivity(contracts, steps=BINOMIAL_STEPS):
    """Move one acquisition assumption at a time. Failure weight follows p_close."""
    rows = []
    for contract in contracts:
        if contract["rate"] is None or contract["consideration"] != "cash" or not contract["downside"]:
            continue
        if not contract["consideration_per_share"]:
            continue
        for value in P_CLOSE_GRID:
            rows.append(_one(contract, "p_close", value, steps))
        for value in P_PENDING_GRID:
            rows.append(_one(contract, "p_pending", value, steps))
        for factor in DOWNSIDE_FACTORS:
            rows.append(_one(contract, "downside", contract["downside"] * factor, steps))
        for factor in OFFER_FACTORS:
            rows.append(_one(contract, "consideration_per_share", contract["consideration_per_share"] * factor, steps))
        for value in DAYS_TO_CLOSE_GRID:
            rows.append(_one(contract, "days_to_close", value, steps))
    return rows


def _median(values):
    values = [value for value in values if value is not None]
    if not values:
        return None
    return statistics.median(values)


def summarize(deals, contracts, priced, sweeps):
    """Numbers for the report. No winner is declared."""
    both = [row for row in priced if row["deal_radar"] is not None and row["black_scholes"] is not None]
    gaps = [row["deal_radar_minus_black_scholes"] for row in both]
    material_count = 0
    for row in both:
        base = abs(row["black_scholes"])
        if base > 0 and abs(row["deal_radar_minus_black_scholes"]) > 0.20 * base:
            material_count += 1
    by_contract = {}
    for row in sweeps:
        if row["assumption"] != "p_close":
            continue
        by_contract.setdefault(row["contract_id"], []).append(row)
    ranges = []
    bs_ranges = []
    for group in by_contract.values():
        deal_values = [row["deal_radar"] for row in group if row["deal_radar"] is not None]
        bs_values = [row["black_scholes"] for row in group if row["black_scholes"] is not None]
        if deal_values:
            ranges.append(max(deal_values) - min(deal_values))
        if bs_values:
            bs_ranges.append(max(bs_values) - min(bs_values))
    return {
        "deals": len(deals),
        "cash_deals": sum(1 for deal in deals if deal["consideration"] == "cash"),
        "stock_deals": sum(1 for deal in deals if deal["consideration"] == "stock"),
        "contracts": len(contracts),
        "rates_found": sum(1 for contract in contracts if contract["rate"] is not None),
        "rates_missing": sum(1 for contract in contracts if contract["rate"] is None),
        "conventional_priced": sum(1 for row in priced if row["black_scholes"] is not None),
        "deal_radar_priced": sum(1 for row in priced if row["deal_radar"] is not None),
        "median_gap": _median(gaps),
        "material_count": material_count,
        "comparable": len(both),
        "median_p_close_range": _median(ranges),
        "median_bs_range_when_p_close_moves": _median(bs_ranges),
        "claim": CLAIM,
    }
