"""Compare the existing three-scenario price with Black-Scholes on one contract.

Both numbers come from code that is already in the app. Black-Scholes is
black_scholes.price. The deal price is pricing.scenario_value. This module
does not replace either formula.

The scenario weights are the ones scenario_value already uses:

    close   = p_close * resolve
    fail    = (1 - p_close) * resolve
    pending = 1 - resolve

resolve is pricing.resolved_by_expiry. Those three weights sum to 1.
p_pending is not the pending weight. It is the chance the deal later closes
if it is still unresolved when the option expires, and it only moves the
pending stock level:

    pending stock = p_pending * acquisition level + (1 - p_pending) * downside

The pending option is then Black-Scholes at pricing.VOL_PENDING. A separate
termination probability is not an input. A missing price stays missing.
"""
import math

import black_scholes
import pricing
import put_benchmark

MODEL_VERSION = "pricing.scenario_value+black_scholes.price"
MARKET_FIELDS = ("spot", "strike", "days", "bid", "ask")
ASSUMPTION_FIELDS = (
    "downside", "p_close", "p_pending", "days_to_close", "bump",
    "acquisition_price", "exchange_ratio", "acquirer_price", "cash_amount",
    "volatility", "rate",
)


def _num(value):
    return black_scholes._number(value)


def _source(assumptions, field, role):
    sources = assumptions.get("sources") if isinstance(assumptions.get("sources"), dict) else {}
    recorded = sources.get(field)
    return {
        "value": assumptions.get(field),
        "source": recorded if recorded else "not recorded",
        "role": role,
    }


def _years(days):
    return None if days is None else days / 365.0


def _bucket(kind, spot, strike):
    if spot is None or strike is None or spot <= 0 or strike <= 0:
        return None
    ratio = strike / spot
    if kind == "put":
        if ratio < 0.99:
            return "otm"
        if ratio > 1.01:
            return "itm"
        return "atm"
    if kind == "call":
        if ratio > 1.01:
            return "otm"
        if ratio < 0.99:
            return "itm"
        return "atm"
    return None


def _weights(p_close, resolve):
    close = p_close * resolve
    fail = (1.0 - p_close) * resolve
    pending = 1.0 - resolve
    return {"close": close, "fail": fail, "pending": pending, "sum": close + fail + pending}


def compare(assumptions):
    """Price one call or put both ways and, when a quote exists, both errors."""
    assumptions = dict(assumptions or {})
    kind = assumptions.get("kind")
    if kind not in ("call", "put"):
        kind = None
    missing = []
    spot = _num(assumptions.get("spot"))
    strike = _num(assumptions.get("strike"))
    days = _num(assumptions.get("days"))
    rate = _num(assumptions.get("rate"))
    vol = _num(assumptions.get("volatility"))
    if vol is None:
        vol = _num(assumptions.get("vol"))
        if vol is not None:
            assumptions["volatility"] = vol
    downside = _num(assumptions.get("downside"))
    days_to_close = _num(assumptions.get("days_to_close"))
    bid = _num(assumptions.get("bid"))
    ask = _num(assumptions.get("ask"))
    if kind is None:
        missing.append("kind")
    if spot is None or spot <= 0:
        missing.append("spot")
    if strike is None or strike <= 0:
        missing.append("strike")
    if days is None or days < 0:
        missing.append("days")
    if rate is None:
        missing.append("rate")
    if vol is None or vol < 0:
        missing.append("volatility")
    if downside is None or downside <= 0:
        missing.append("downside")
    if days_to_close is None or days_to_close <= 0:
        missing.append("days_to_close")

    leveled = put_benchmark._for_level(assumptions)
    gaps = put_benchmark._level_gaps(leveled)
    missing.extend(gaps)
    level, _gap = black_scholes._level(leveled)
    if not gaps and (level is None or level <= 0):
        missing.append("offer")
        level = None

    p_close = _num(assumptions.get("p_close"))
    p_pending = _num(assumptions.get("p_pending"))
    if p_close is None or not 0.0 <= p_close <= 1.0:
        missing.append("p_close")
    if p_pending is None or not 0.0 <= p_pending <= 1.0:
        missing.append("p_pending")

    notes = []
    if assumptions.get("p_fail") is not None or assumptions.get("failure_probability") is not None:
        notes.append("A separate failure probability was ignored. The fail weight is (1 - p_close) times resolve.")
    if assumptions.get("implied_volatility") is not None:
        notes.append("An implied volatility on the contract was not used. Both models share the volatility input.")

    midpoint = None
    if bid is None or ask is None:
        notes.append("No complete bid and ask, so there is no market midpoint.")
    elif bid < 0 or ask < 0 or ask < bid:
        notes.append("The bid and ask are not a usable quote.")
        missing.append("bid_ask")
    else:
        midpoint = (bid + ask) / 2.0
        if midpoint == 0:
            notes.append("The midpoint is zero, so a percentage error is not meaningful.")

    option_ready = not any(name in missing for name in ("kind", "spot", "strike", "days", "rate", "volatility"))
    plain = None
    if option_ready:
        priced = black_scholes.price(spot, strike, _years(days), rate, vol)
        plain = None if priced is None else priced[kind]

    deal_ready = option_ready and not any(
        name in missing for name in ("downside", "days_to_close", "p_close", "p_pending", "offer", "consideration",
                                      "acquisition_price", "exchange_ratio", "acquirer_price", "cash_amount")
    )
    resolve = None
    weights = None
    scenarios = None
    fair = None
    if deal_ready:
        resolve = pricing.resolved_by_expiry(days, days_to_close)
        weights = _weights(p_close, resolve)
        deal = {
            "offer": level,
            "downside": downside,
            "spot": spot,
            "cash": assumptions.get("consideration") == "cash",
        }
        bump = _num(assumptions.get("bump"))
        if bump is not None:
            deal["bump"] = bump
        observed = midpoint if midpoint is not None else 0.0
        out = pricing.scenario_value(
            deal,
            {"kind": kind, "strike": strike, "days": days, "rate": rate, "vol": vol, "premium": observed},
            {"p_close": p_close, "resolve": resolve, "p_pending": p_pending},
        )
        fair = out["fair"]
        scenarios = out["scenarios"]

    dr_abs = None if fair is None or midpoint is None else abs(fair - midpoint)
    bs_abs = None if plain is None or midpoint is None else abs(plain - midpoint)
    smaller = None
    if dr_abs is not None and bs_abs is not None:
        if abs(dr_abs - bs_abs) <= 1e-12:
            smaller = "tie"
        elif dr_abs < bs_abs:
            smaller = "deal_radar"
        else:
            smaller = "black_scholes"
    percent_gap = None
    if dr_abs is not None and bs_abs not in (None, 0):
        percent_gap = (bs_abs - dr_abs) / bs_abs

    def percent_error(error):
        if error is None or midpoint is None or midpoint <= 0:
            return None
        return error / midpoint

    provenance = {field: _source(assumptions, field, "market" if field in MARKET_FIELDS else "assumption")
                  for field in MARKET_FIELDS + ASSUMPTION_FIELDS}
    provenance["volatility"]["role"] = "market" if str(provenance["volatility"]["source"]).startswith("realized") else "assumption" if provenance["volatility"]["source"] != "not recorded" else "unspecified"
    provenance["rate"]["role"] = "market" if provenance["rate"]["source"] not in ("not recorded",) and "assumption" not in str(provenance["rate"]["source"]) else "assumption"

    return {
        "model_version": MODEL_VERSION,
        "kind": kind,
        "moneyness": None if spot is None or strike is None or spot <= 0 else strike / spot,
        "bucket": _bucket(kind, spot, strike),
        "otm": None if kind is None or spot is None or strike is None else (strike < spot if kind == "put" else strike > spot),
        "consideration": assumptions.get("consideration"),
        "acquisition_level": None if level is None or gaps else level,
        "shared_inputs": {
            "spot": spot,
            "strike": strike,
            "days": days,
            "years": _years(days),
            "rate": rate,
            "volatility": vol,
            "dividend": 0.0,
            "year_fraction": "days/365, the same count used by pricing.scenario_value and black_scholes.price",
        },
        "market": {"bid": bid, "ask": ask, "midpoint": midpoint},
        "deal_radar": {
            "implementation": "pricing.scenario_value",
            "value": fair,
            "scenarios": scenarios,
            "weights": weights,
            "resolve": resolve,
            "p_close": None if "p_close" in missing else p_close,
            "p_pending": None if "p_pending" in missing else p_pending,
            "pending_stock": None if not deal_ready else p_pending * level + (1.0 - p_pending) * downside,
            "close_volatility": pricing.VOL_PINNED_CASH if assumptions.get("consideration") == "cash" else (None if vol is None else vol * pricing.STOCK_DEAL_VOL_FACTOR),
            "pending_volatility": pricing.VOL_PENDING,
            "break_volatility": vol,
            "method": "Pending is a Black-Scholes price at the blended stock and volatility 0.18. It is neither the close payoff nor the break payoff. The pending weight is the chance the deal is still unresolved at expiration.",
        },
        "black_scholes": {
            "implementation": "black_scholes.price",
            "value": plain,
        },
        "errors": {
            "deal_radar_absolute": dr_abs,
            "black_scholes_absolute": bs_abs,
            "deal_radar_percent": percent_error(dr_abs),
            "black_scholes_percent": percent_error(bs_abs),
            "smaller_absolute_error": smaller,
            "absolute_error_difference": None if dr_abs is None or bs_abs is None else bs_abs - dr_abs,
            "percent_difference_in_absolute_errors": percent_gap,
            "percent_difference_definition": "(Black-Scholes absolute error - Deal Radar absolute error) / Black-Scholes absolute error. Positive means Deal Radar is closer to the midpoint on this contract. It is not a performance claim.",
        },
        "provenance": provenance,
        "missing": missing,
        "notes": notes,
        "independent_of_the_quote": assumptions.get("volatility_independent") is True,
    }


def sensitivity(assumptions, grids=None):
    """Move one assumption at a time. The bid, ask, spot, and strike stay put."""
    assumptions = dict(assumptions or {})
    base = compare(assumptions)
    if grids is None:
        grids = {}
        if _num(assumptions.get("p_close")) is not None:
            grids["p_close"] = [round(i / 10.0, 1) for i in range(0, 11)]
        if _num(assumptions.get("p_pending")) is not None:
            grids["p_pending"] = [round(i / 10.0, 1) for i in range(0, 11)]
        down = _num(assumptions.get("downside"))
        if down is not None and down > 0:
            grids["downside"] = [round(down * factor, 6) for factor in (0.7, 0.85, 1.0, 1.15, 1.3)]
        vol = _num(assumptions.get("volatility"))
        if vol is None:
            vol = _num(assumptions.get("vol"))
        if vol is not None and vol > 0:
            grids["volatility"] = [0.10, 0.20, 0.35, 0.50, 0.80]
        days = _num(assumptions.get("days"))
        if days is not None and days > 0:
            grids["days"] = sorted(set(max(0, int(days + shift)) for shift in (-60, -30, 0, 30, 60, 120)))
    sweeps = []
    for name, values in grids.items():
        if name in MARKET_FIELDS:
            continue
        points = []
        for value in values:
            altered = dict(assumptions)
            altered[name] = value
            sources = dict(altered.get("sources") or {})
            sources[name] = "sensitivity-assumption"
            altered["sources"] = sources
            priced = compare(altered)
            points.append({
                "value": value,
                "deal_radar": priced["deal_radar"]["value"],
                "black_scholes": priced["black_scholes"]["value"],
                "market_midpoint": priced["market"]["midpoint"],
                "missing": priced["missing"],
            })
        sweeps.append({"assumption": name, "role": "assumption", "points": points})
    return {
        "model_version": MODEL_VERSION,
        "base": base,
        "sweeps": sweeps,
        "market_inputs_held": ["spot", "strike", "bid", "ask"],
        "notes": [
            "Each sweep changes one assumption and prices both models again on the same contract.",
            "The existing model has no termination probability apart from (1 - p_close) times resolve, so that probability is not swept.",
        ],
    }


def _mean(values):
    return None if not values else sum(values) / float(len(values))


def aggregate(rows):
    """Score stored comparisons. An empty list is an empty test, not a win."""
    evaluated = [row for row in rows if row.get("status") == "evaluated"]
    excluded = [row for row in rows if row.get("status") != "evaluated"]

    def pack(side):
        absolute = [row[side] for row in evaluated if row.get(side) is not None]
        percent = [row[side.replace("_absolute", "_percent")] for row in evaluated
                   if row.get(side.replace("_absolute", "_percent")) is not None]
        squared = [value * value for value in absolute]
        return {
            "count": len(absolute),
            "mae": _mean(absolute),
            "rmse": None if not squared else math.sqrt(sum(squared) / float(len(squared))),
            "mape": _mean(percent),
            "mape_count": len(percent),
        }

    def by(key):
        groups = {}
        for row in evaluated:
            label = row.get(key) or "missing"
            groups.setdefault(label, []).append(row)
        return {label: {"count": len(group),
                        "deal_radar_mae": _mean([r["deal_radar_absolute"] for r in group if r.get("deal_radar_absolute") is not None]),
                        "black_scholes_mae": _mean([r["black_scholes_absolute"] for r in group if r.get("black_scholes_absolute") is not None])}
                for label, group in sorted(groups.items())}

    closer = {"deal_radar": 0, "black_scholes": 0, "tie": 0}
    for row in evaluated:
        winner = row.get("smaller_absolute_error")
        if winner in closer:
            closer[winner] += 1
    scored = closer["deal_radar"] + closer["black_scholes"] + closer["tie"]
    reasons = {}
    for row in excluded:
        for reason in row.get("reasons") or [row.get("reason") or "excluded"]:
            reasons[reason] = reasons.get(reason, 0) + 1
    return {
        "evaluated": len(evaluated),
        "excluded": len(excluded),
        "deal_radar": pack("deal_radar_absolute"),
        "black_scholes": pack("black_scholes_absolute"),
        "closer_absolute_error": closer,
        "deal_radar_closer_share": None if scored == 0 else closer["deal_radar"] / float(scored),
        "by_kind": by("kind"),
        "by_moneyness": by("bucket"),
        "by_consideration": by("consideration"),
        "exclusion_reasons": reasons,
        "conclusion": "No historical contract was scored." if not evaluated else "Scored only the contracts with a stored quote and stored inputs. This is not a claim about contracts that were excluded.",
    }
