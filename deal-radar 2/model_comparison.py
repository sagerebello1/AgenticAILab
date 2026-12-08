"""Price one contract with Deal Radar, Black-Scholes, and the CRR binomial tree.

Deal Radar is pricing.scenario_value. Black-Scholes is black_scholes.price.
Both still go through option_comparison.compare, so this file does not keep
a second copy of either formula. The binomial price is binomial.price.

A difference between two model prices is not an accuracy result. An error
against a later expiration payoff is a realized-payoff result. An error
against a bid/ask midpoint is a market-price result. Those three stay separate.
"""
import math

import binomial
import option_comparison

MODEL_VERSION = option_comparison.MODEL_VERSION + "+binomial.crr"
EXCLUDED_FROM_PRICING = (
    "outcome", "outcome_date", "closing_date", "expiration_spot",
    "expiration_price", "realized_payoff",
)


def _gap(left, right, reference):
    if left is None or right is None:
        return {"absolute": None, "percent_of_reference": None}
    absolute = abs(left - right)
    percent = None if reference in (None, 0) else absolute / abs(reference)
    return {"absolute": absolute, "percent_of_reference": percent}


def payoff(kind, strike, expiration_spot):
    """Intrinsic value at expiration. This is not a premium paid on the valuation date."""
    strike = option_comparison._num(strike)
    spot = option_comparison._num(expiration_spot)
    if kind not in ("call", "put") or strike is None or spot is None or strike <= 0 or spot <= 0:
        return None
    if kind == "call":
        return max(spot - strike, 0.0)
    return max(strike - spot, 0.0)


def compare_all(assumptions, steps=100, exercise="european"):
    """Three theoretical prices from one input dict. Outcome fields are not priced."""
    assumptions = dict(assumptions or {})
    leaked = [name for name in EXCLUDED_FROM_PRICING if assumptions.get(name) not in (None, "")]
    for name in EXCLUDED_FROM_PRICING:
        assumptions.pop(name, None)
    compared = option_comparison.compare(assumptions)
    tree = None
    shared = compared["shared_inputs"]
    if compared["kind"] in ("call", "put") and None not in (
        shared["spot"], shared["strike"], shared["years"], shared["rate"], shared["volatility"]
    ):
        tree = binomial.price(
            shared["spot"], shared["strike"], shared["years"], shared["rate"], shared["volatility"],
            kind=compared["kind"], steps=steps, exercise=exercise, dividend=shared.get("dividend") or 0.0,
        )
    binomial_value = None if tree is None else tree["value"]
    deal = compared["deal_radar"]["value"]
    plain = compared["black_scholes"]["value"]
    notes = list(compared["notes"])
    if leaked:
        notes.append("Deal outcome and the expiration stock price were not used as pricing inputs.")
    if tree is None and "rate" not in compared["missing"] and "volatility" not in compared["missing"]:
        notes.append("The binomial tree was not priced. The step count, exercise style, or risk-neutral probability was not usable.")
    return {
        "model_version": MODEL_VERSION,
        "experiment": "theoretical",
        "claim": "These are three formulas on the same inputs. A difference between them is not evidence that one is more accurate.",
        "kind": compared["kind"],
        "consideration": compared["consideration"],
        "bucket": compared["bucket"],
        "shared_inputs": shared,
        "market": compared["market"],
        "deal_radar": compared["deal_radar"],
        "black_scholes": compared["black_scholes"],
        "binomial": {
            "implementation": "binomial.price",
            "value": binomial_value,
            "steps": None if tree is None else tree["steps"],
            "exercise": exercise if exercise in ("european", "american") else None,
            "up": None if tree is None else tree["up"],
            "down": None if tree is None else tree["down"],
            "risk_neutral_probability": None if tree is None else tree["risk_neutral_probability"],
            "assumptions": binomial.ASSUMPTIONS,
        },
        "model_differences": {
            "definition": "Absolute difference is the distance between two theoretical prices. The percentage divides that distance by the reference price. Neither number is an error against a market quote.",
            "deal_radar_vs_black_scholes": _gap(deal, plain, plain),
            "deal_radar_vs_binomial": _gap(deal, binomial_value, binomial_value),
            "black_scholes_vs_binomial": _gap(plain, binomial_value, plain),
        },
        "missing": compared["missing"],
        "notes": notes,
        "provenance": compared["provenance"],
    }


def _signed(model_price, actual):
    if model_price is None or actual is None:
        return None
    return model_price - actual


def score_realized(priced, kind, strike, expiration_spot):
    """Compare each theoretical price with the expiration intrinsic value."""
    cash = payoff(kind, strike, expiration_spot)
    return {
        "experiment": "realized_payoff",
        "claim": "The realized number is the option's intrinsic value at expiration. It is not the premium the option traded for on the valuation date.",
        "limitation": "An upfront premium and a later payoff are different cash flows. This error is not discounted, and it is not a market-price error.",
        "expiration_spot": option_comparison._num(expiration_spot),
        "payoff": cash,
        "errors": {
            "deal_radar": _error(priced["deal_radar"]["value"], cash),
            "black_scholes": _error(priced["black_scholes"]["value"], cash),
            "binomial": _error(priced["binomial"]["value"], cash),
        },
    }


def score_market(priced):
    """Compare each theoretical price with the stored midpoint, when one exists."""
    midpoint = priced["market"]["midpoint"]
    return {
        "experiment": "market_price",
        "claim": "The reference is the historical bid/ask midpoint. It is not the expiration payoff.",
        "midpoint": midpoint,
        "errors": {
            "deal_radar": _error(priced["deal_radar"]["value"], midpoint),
            "black_scholes": _error(priced["black_scholes"]["value"], midpoint),
            "binomial": _error(priced["binomial"]["value"], midpoint),
        },
    }


def _error(model_price, actual):
    signed = _signed(model_price, actual)
    if signed is None:
        return {"signed": None, "absolute": None, "squared": None}
    return {"signed": signed, "absolute": abs(signed), "squared": signed * signed}


def _mean(values):
    values = [value for value in values if value is not None]
    if not values:
        return None
    return sum(values) / float(len(values))


def _rmse(squared):
    squared = [value for value in squared if value is not None]
    if not squared:
        return None
    return math.sqrt(sum(squared) / float(len(squared)))


def summarize(rows, experiment):
    """MAE, RMSE, and signed bias for one experiment. An empty sample stays empty."""
    evaluated = [row for row in rows if row.get("status") == "evaluated"]

    def pack(model):
        signed = []
        absolute = []
        squared = []
        for row in evaluated:
            cell = ((row.get("errors") or {}).get(model) or {})
            signed.append(cell.get("signed"))
            absolute.append(cell.get("absolute"))
            squared.append(cell.get("squared"))
        return {
            "count": len([value for value in absolute if value is not None]),
            "mae": _mean(absolute),
            "rmse": _rmse(squared),
            "bias": _mean(signed),
            "bias_definition": "model price minus the reference. Positive means the model was higher than the reference.",
        }

    def grouped(key):
        groups = {}
        for row in evaluated:
            groups.setdefault(row.get(key) or "missing", []).append(row)
        return {label: {model: pack_group(group, model) for model in ("deal_radar", "black_scholes", "binomial")}
                for label, group in sorted(groups.items())}

    def pack_group(group, model):
        absolute = [((row.get("errors") or {}).get(model) or {}).get("absolute") for row in group]
        signed = [((row.get("errors") or {}).get(model) or {}).get("signed") for row in group]
        squared = [((row.get("errors") or {}).get(model) or {}).get("squared") for row in group]
        return {"count": len([value for value in absolute if value is not None]), "mae": _mean(absolute), "rmse": _rmse(squared), "bias": _mean(signed)}

    count = len(evaluated)
    if count == 0:
        conclusion = "No contract was scored."
    elif count < 30:
        conclusion = "The scored sample has fewer than 30 contracts. The results are inconclusive."
    else:
        conclusion = "The metrics describe this scored sample only. They are not a claim that one model is better outside it."
    reasons = {}
    for row in rows:
        if row.get("status") == "evaluated":
            continue
        for reason in row.get("reasons") or ["excluded"]:
            reasons[reason] = reasons.get(reason, 0) + 1
    return {
        "experiment": experiment,
        "evaluated": count,
        "excluded": len(rows) - count,
        "deal_radar": pack("deal_radar"),
        "black_scholes": pack("black_scholes"),
        "binomial": pack("binomial"),
        "by_kind": grouped("kind"),
        "by_outcome": grouped("outcome"),
        "by_consideration": grouped("consideration"),
        "exclusion_reasons": reasons,
        "conclusion": conclusion,
    }
