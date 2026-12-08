"""Three experiments. Each one says which reference it uses.

theoretical: the three model prices and the gaps between them.
realized: each model price against the intrinsic value at expiration.
market: each model price against a validated historical midpoint.

A missing input excludes the contract. Outcome fields are stored for the
group tables and are not passed into the pricing formulas.
"""
from datetime import date

import model_comparison
from historical.option_backtest import open_deals_readonly
from historical.research_prepare import validate_quote
from historical.research_store import insert_result, latest_results, start_run

EXPERIMENTS = ("theoretical", "realized", "market")


def _day(value):
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _assumptions(contract):
    """Pricing inputs only. The expiration price and the deal outcome stay out."""
    return {
        "kind": contract.get("kind"),
        "spot": contract.get("underlying_price", contract.get("spot")),
        "strike": contract.get("strike"),
        "days": contract.get("days"),
        "rate": contract.get("rate"),
        "volatility": contract.get("volatility"),
        "downside": contract.get("downside"),
        "days_to_close": contract.get("days_to_close"),
        "p_close": contract.get("p_close"),
        "p_pending": contract.get("p_pending"),
        "consideration": contract.get("consideration"),
        "acquisition_price": contract.get("consideration_per_share", contract.get("acquisition_price")),
        "cash_amount": contract.get("consideration_per_share", contract.get("cash_amount")),
        "exchange_ratio": contract.get("exchange_ratio"),
        "acquirer_price": contract.get("acquirer_price"),
        "bid": contract.get("bid"),
        "ask": contract.get("ask"),
        "bump": contract.get("bump"),
        "sources": contract.get("sources") or {},
    }


def _days(contract):
    if contract.get("days") is not None:
        return contract.get("days")
    start = _day(contract.get("valuation_date"))
    end = _day(contract.get("expiration"))
    if start is None or end is None or end < start:
        return None
    return (end - start).days


def _row_base(contract):
    return {
        "contract_id": contract.get("contract_id"),
        "ticker": contract.get("target_ticker") or contract.get("ticker"),
        "kind": contract.get("kind"),
        "consideration": contract.get("consideration"),
        "outcome": contract.get("outcome"),
        "origin": contract.get("origin"),
        "valuation_date": contract.get("valuation_date"),
        "expiration": contract.get("expiration"),
    }


def run_theoretical(contracts, steps=100, exercise="european"):
    rows = []
    for contract in contracts:
        base = _row_base(contract)
        assumptions = _assumptions(contract)
        assumptions["days"] = _days(contract)
        if contract.get("origin") not in ("actual", "hypothetical", None):
            base.update(status="excluded", reasons=["The contract is not marked actual or hypothetical."])
            rows.append(base)
            continue
        if contract.get("origin") == "hypothetical" and any(contract.get(name) is not None for name in ("bid", "ask", "midpoint")):
            base.update(status="excluded", reasons=["A hypothetical contract cannot carry a market quote."])
            rows.append(base)
            continue
        priced = model_comparison.compare_all(assumptions, steps=steps, exercise=exercise)
        values = [priced["deal_radar"]["value"], priced["black_scholes"]["value"], priced["binomial"]["value"]]
        if all(value is None for value in values):
            base.update(status="excluded", reasons=priced["missing"] or ["A pricing input is missing."], prices=priced)
            rows.append(base)
            continue
        base.update(status="evaluated", reasons=[], prices=priced, errors={})
        rows.append(base)
    summary = {
        "experiment": "theoretical",
        "evaluated": sum(1 for row in rows if row["status"] == "evaluated"),
        "excluded": sum(1 for row in rows if row["status"] != "evaluated"),
        "claim": "Theoretical comparison only. Model differences are not accuracy.",
    }
    return summary, rows


def run_realized(contracts, steps=100, exercise="european"):
    rows = []
    for contract in contracts:
        base = _row_base(contract)
        assumptions = _assumptions(contract)
        assumptions["days"] = _days(contract)
        expiration_spot = contract.get("expiration_spot")
        if expiration_spot in (None, ""):
            base.update(status="excluded", reasons=["No stock close is stored on the expiration date."])
            rows.append(base)
            continue
        priced = model_comparison.compare_all(assumptions, steps=steps, exercise=exercise)
        scored = model_comparison.score_realized(priced, assumptions["kind"], assumptions["strike"], expiration_spot)
        errors = scored["errors"]
        ready = [errors[name]["absolute"] for name in ("deal_radar", "black_scholes", "binomial")]
        if all(value is None for value in ready):
            reasons = list(priced["missing"])
            if scored["payoff"] is None:
                reasons.append("The expiration payoff could not be calculated.")
            base.update(status="excluded", reasons=reasons or ["A pricing input is missing."], realized=scored)
            rows.append(base)
            continue
        base.update(status="evaluated", reasons=[], realized=scored, errors=errors)
        rows.append(base)
    summary = model_comparison.summarize(rows, "realized_payoff")
    summary["claim"] = "Realized-payoff validation. The reference is the intrinsic value at expiration, not a historical option premium."
    return summary, rows


def run_market(contracts, steps=100, exercise="european"):
    rows = []
    for contract in contracts:
        base = _row_base(contract)
        if contract.get("origin") == "hypothetical":
            base.update(status="excluded", reasons=["A hypothetical contract has no historical option quote."])
            rows.append(base)
            continue
        session = _day(contract.get("valuation_date"))
        quote_day = _day(contract.get("quote_timestamp"))
        reasons = validate_quote(contract.get("bid"), contract.get("ask"), quote_day, session)
        if session is None:
            reasons.append("The valuation date is missing.")
        if contract.get("bid") is None and contract.get("ask") is None:
            reasons = ["No historical bid or ask is stored."]
        if reasons:
            base.update(status="excluded", reasons=reasons)
            rows.append(base)
            continue
        assumptions = _assumptions(contract)
        assumptions["days"] = _days(contract)
        priced = model_comparison.compare_all(assumptions, steps=steps, exercise=exercise)
        scored = model_comparison.score_market(priced)
        errors = scored["errors"]
        ready = [errors[name]["absolute"] for name in ("deal_radar", "black_scholes", "binomial")]
        if all(value is None for value in ready) or scored["midpoint"] is None:
            base.update(status="excluded", reasons=priced["missing"] or ["A pricing input is missing."], market=scored)
            rows.append(base)
            continue
        base.update(status="evaluated", reasons=[], market=scored, errors=errors)
        rows.append(base)
    summary = model_comparison.summarize(rows, "market_price")
    summary["claim"] = "Market-price validation. The reference is the historical midpoint. This run does not use the expiration payoff."
    return summary, rows


def execute(experiment, contracts, steps=100, exercise="european"):
    if experiment == "theoretical":
        return run_theoretical(contracts, steps, exercise)
    if experiment == "realized":
        return run_realized(contracts, steps, exercise)
    if experiment == "market":
        return run_market(contracts, steps, exercise)
    raise ValueError("Unknown experiment.")


def store_run(conn, experiment, summary, rows):
    run_id = start_run(conn, experiment, len(rows), summary.get("evaluated"), summary.get("excluded"), summary.get("claim"))
    for row in rows:
        insert_result(conn, run_id, row.get("contract_id"), row["status"], row)
    summary = dict(summary)
    summary["run_id"] = run_id
    summary["stored"] = True
    return summary


def stored_metrics(conn):
    found = {}
    for experiment in EXPERIMENTS:
        run, rows = latest_results(conn, experiment)
        if run is None:
            found[experiment] = {"evaluated": 0, "excluded": 0, "conclusion": "No run is stored.", "rows": 0}
            continue
        if experiment == "theoretical":
            found[experiment] = {
                "run_id": run["id"],
                "evaluated": run["evaluated"],
                "excluded": run["excluded"],
                "conclusion": "Theoretical comparison only. Model differences are not accuracy.",
                "rows": len(rows),
            }
        else:
            summary = model_comparison.summarize(rows, experiment)
            summary["run_id"] = run["id"]
            found[experiment] = summary
    return found


def quality(deals_conn=None, research_conn=None, quote_count=0):
    from historical.research_prepare import inventory
    own = deals_conn is None
    deals_conn = deals_conn or open_deals_readonly()
    if deals_conn is None:
        report = {"verified_targets": 0, "reason": "The filings database is not on this machine."}
    else:
        report = inventory(deals_conn)
        if own:
            deals_conn.close()
    report["historical_option_quotes"] = quote_count
    report["research_contracts"] = 0
    report["actual_contracts"] = 0
    report["hypothetical_contracts"] = 0
    if research_conn is not None:
        if "research_contracts" in {row[0] for row in research_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            report["research_contracts"] = research_conn.execute("SELECT COUNT(*) FROM research_contracts").fetchone()[0]
            report["actual_contracts"] = research_conn.execute("SELECT COUNT(*) FROM research_contracts WHERE origin='actual'").fetchone()[0]
            report["hypothetical_contracts"] = research_conn.execute("SELECT COUNT(*) FROM research_contracts WHERE origin='hypothetical'").fetchone()[0]
    report["experiments"] = {
        "theoretical": "Can run when a contract has its pricing inputs. None are stored yet." if report["research_contracts"] == 0 else "Stored research contracts can be priced.",
        "realized_payoff": "Needs a stock close on the expiration date. An outcome date is not that close.",
        "market_price": "Needs a valid historical bid and ask. Stored option quotes: %d." % quote_count,
    }
    report["testable_market_contracts"] = 0 if quote_count == 0 else report["actual_contracts"]
    report["conclusion"] = "No actual listed contract can be scored against a historical option quote. Theoretical and realized-payoff tests still require a labeled contract and the missing inputs above. Results would be inconclusive until that sample exists."
    return report
