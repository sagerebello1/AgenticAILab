"""Score model prices against a historical option midpoint.

The acquisition settings are the ones fixed in the hypothetical experiment.
They are not refit to these quotes. A missing quote stays missing. The
expiration payoff is not used as the premium.
"""
import math

import model_comparison
from historical.hypothetical_experiment import (
    BASE_DAYS_TO_CLOSE, BASE_P_CLOSE, BASE_P_PENDING, _day,
)
from historical.research_prepare import realized_volatility, validate_quote
from historical.treasury_yields import rate_for

VOL_WINDOW = 20
ASSUMPTION_NOTE = "Close probability 0.70, pending-stock probability 0.60, and 180 days to the expected close were fixed before any option quote was scored. They were not chosen to shrink these errors."


def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _maturity(days):
    if days is None:
        return None
    if 1 <= days <= 45:
        return 30
    if 46 <= days <= 75:
        return 60
    if 76 <= days <= 120:
        return 90
    return None


def _mean(values):
    values = [value for value in values if value is not None]
    if not values:
        return None
    return sum(values) / float(len(values))


def _rmse(values):
    values = [value for value in values if value is not None]
    if not values:
        return None
    return math.sqrt(sum(value * value for value in values) / float(len(values)))


def evaluate_quote(quote, deal, bars, yield_rows):
    """One real quote. Returns a scored row or an exclusion. Does not invent a bid or an ask."""
    reasons = []
    if quote.get("origin") == "hypothetical":
        reasons.append("A hypothetical contract has no historical option quote.")
    valuation = _day(quote.get("valuation_date") or quote.get("date"))
    announced = None if deal is None else _day(deal.get("announcement_date"))
    if deal is None:
        reasons.append("No research acquisition matches this ticker on or before the quote date.")
    elif announced is None or valuation is None or valuation <= announced:
        reasons.append("The quote is not after the announcement.")
    expiration = _day(quote.get("expiration"))
    if valuation is None:
        reasons.append("The quote has no valuation date.")
    if expiration is None or valuation is None or expiration < valuation:
        reasons.append("The expiration is missing or already past.")
    days = None if valuation is None or expiration is None or expiration < valuation else (expiration - valuation).days
    kind = (quote.get("kind") or quote.get("call_put") or "").lower()
    if kind in ("c", "call"):
        kind = "call"
    elif kind in ("p", "put"):
        kind = "put"
    else:
        kind = None
        reasons.append("The contract kind is missing.")
    bid = _num(quote.get("bid"))
    ask = _num(quote.get("ask"))
    reasons.extend(validate_quote(bid, ask, valuation, valuation))
    spot = None
    prior = []
    if valuation is not None:
        for day, close in bars:
            if day < valuation:
                prior.append(close)
            elif day == valuation:
                spot = close
    if spot is None and valuation is not None:
        reasons.append("No stock close is stored on the valuation date.")
    volatility = realized_volatility(prior, VOL_WINDOW) if len(prior) >= VOL_WINDOW + 1 else None
    if volatility is None and valuation is not None:
        reasons.append("Fewer than 20 closes are stored before the valuation date.")
    horizon = _maturity(days)
    rate = {"rate": None, "status": "missing", "source": "The option's life is outside the 1-month, 2-month, and 3-month Treasury mapping, so no rate was chosen."}
    if horizon is not None and valuation is not None:
        rate = rate_for(yield_rows, valuation, horizon)
    if rate["rate"] is None:
        reasons.append(rate["source"])
    strike = _num(quote.get("strike"))
    if strike is None or strike <= 0:
        reasons.append("The strike is missing.")
    blocking = [reason for reason in reasons if reason]
    if blocking:
        return {"status": "excluded", "reasons": list(dict.fromkeys(blocking)), "ticker": None if deal is None else deal.get("target_ticker"),
                "consideration": None if deal is None else deal.get("consideration"), "kind": kind, "contract_id": quote.get("contract_id")}
    assumptions = {
        "kind": kind,
        "spot": spot,
        "strike": strike,
        "days": days,
        "rate": rate["rate"],
        "volatility": volatility,
        "downside": deal.get("price_before") if deal.get("price_before") and deal.get("price_before") > 0 else None,
        "days_to_close": BASE_DAYS_TO_CLOSE,
        "p_close": BASE_P_CLOSE,
        "p_pending": BASE_P_PENDING,
        "consideration": deal.get("consideration"),
        "acquisition_price": deal.get("offer_price") if deal.get("consideration") == "cash" else None,
        "cash_amount": deal.get("offer_price") if deal.get("consideration") == "cash" else None,
        "exchange_ratio": deal.get("exchange_ratio"),
        "acquirer_price": None,
        "bid": bid,
        "ask": ask,
        "sources": {
            "spot": "historical_stock_prices close on the quote date",
            "volatility": "realized-close-to-close-20 before the quote date",
            "rate": rate["source"],
            "downside": "pre-specified experiment downside: the close before the announcement",
            "p_close": ASSUMPTION_NOTE,
            "p_pending": ASSUMPTION_NOTE,
            "days_to_close": ASSUMPTION_NOTE,
            "bid": quote.get("data_source") or "option-quote",
            "ask": quote.get("data_source") or "option-quote",
        },
    }
    priced = model_comparison.compare_all(assumptions, steps=100, exercise="european")
    scored = model_comparison.score_market(priced)
    errors = scored["errors"]
    ready = [errors[name]["absolute"] for name in ("deal_radar", "black_scholes", "binomial") if errors[name]["absolute"] is not None]
    if scored["midpoint"] is None or not ready:
        missing = list(priced["missing"])
        return {"status": "excluded", "reasons": missing or ["A model input is missing."], "ticker": deal.get("target_ticker"),
                "consideration": deal.get("consideration"), "kind": kind, "contract_id": quote.get("contract_id"), "midpoint": scored["midpoint"]}
    return {
        "status": "evaluated",
        "reasons": [],
        "contract_id": quote.get("contract_id"),
        "ticker": deal.get("target_ticker"),
        "consideration": deal.get("consideration"),
        "kind": kind,
        "midpoint": scored["midpoint"],
        "errors": errors,
        "deal_radar": priced["deal_radar"]["value"],
        "black_scholes": priced["black_scholes"]["value"],
        "binomial": priced["binomial"]["value"],
        "claim": "Market-price validation against the historical midpoint. This is not an expiration payoff.",
        "assumptions_fixed_before_scoring": True,
    }


def metrics(rows):
    """MAE, RMSE, and bias. Bias is model price minus midpoint."""
    evaluated = [row for row in rows if row.get("status") == "evaluated"]

    def pack(group, model):
        signed = [((row.get("errors") or {}).get(model) or {}).get("signed") for row in group]
        return {
            "count": len([value for value in signed if value is not None]),
            "mae": _mean([abs(value) for value in signed if value is not None]),
            "rmse": _rmse(signed),
            "bias": _mean(signed),
        }

    def split(key):
        groups = {}
        for row in evaluated:
            groups.setdefault(row.get(key) or "missing", []).append(row)
        return {label: {model: pack(group, model) for model in ("deal_radar", "black_scholes", "binomial")}
                for label, group in sorted(groups.items())}

    reasons = {}
    for row in rows:
        if row.get("status") == "evaluated":
            continue
        for reason in row.get("reasons") or ["excluded"]:
            reasons[reason] = reasons.get(reason, 0) + 1
    count = len(evaluated)
    packs = {model: pack(evaluated, model) for model in ("deal_radar", "black_scholes", "binomial")}
    if count == 0:
        conclusion = "No historical option midpoint was scored. No model is more accurate on this sample."
    elif any(packs[model]["count"] == 0 for model in packs) or count < 30:
        conclusion = "Fewer than 30 contracts have all three prices, or one model was not scored. The comparison is inconclusive."
    else:
        ranked = sorted((packs[model]["mae"], model) for model in packs)
        if abs(ranked[0][0] - ranked[1][0]) / ranked[1][0] < 0.05:
            conclusion = "The mean absolute errors are within 5 percent of each other. That is not a performance claim."
        else:
            conclusion = "On this scored sample, the lowest mean absolute error is %s. This describes these contracts only." % ranked[0][1].replace("_", " ")
    return {
        "evaluated": count,
        "excluded": len(rows) - count,
        "deal_radar": pack(evaluated, "deal_radar"),
        "black_scholes": pack(evaluated, "black_scholes"),
        "binomial": pack(evaluated, "binomial"),
        "by_consideration": split("consideration"),
        "by_kind": split("kind"),
        "exclusion_reasons": reasons,
        "conclusion": conclusion,
        "reference": "historical bid/ask midpoint",
        "not_used_as_premium": "expiration intrinsic value",
    }
