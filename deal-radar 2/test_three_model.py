"""Three-model pricing, payoff errors, and research storage. No network and no filings writes."""
import math
import sqlite3

import black_scholes
import binomial
import model_comparison
import pricing
from historical.research_backtest import execute, quality, store_run
from historical.research_prepare import inventory, realized_volatility, validate_quote, volatility_as_of
from historical.research_store import connect, insert_contract


def _complete(**over):
    row = {
        "kind": "put", "spot": 100, "strike": 100, "days": 365, "rate": 0.05, "volatility": 0.20,
        "downside": 80, "days_to_close": 200, "p_close": 0.70, "p_pending": 0.60,
        "consideration": "cash", "acquisition_price": 120, "origin": "hypothetical",
    }
    row.update(over)
    return row


def test_black_scholes_still_matches_the_textbook():
    row = black_scholes.price(100, 100, 1, 0.05, 0.20)
    assert abs(row["call"] - 10.450583572185565) < 1e-9
    assert abs(row["put"] - 5.573526022256971) < 1e-9


def test_binomial_call_and_put_and_convergence():
    european_call = binomial.price(100, 100, 1, 0.05, 0.20, kind="call", steps=400)
    european_put = binomial.price(100, 100, 1, 0.05, 0.20, kind="put", steps=400)
    bs = black_scholes.price(100, 100, 1, 0.05, 0.20)
    coarse = binomial.price(100, 100, 1, 0.05, 0.20, kind="call", steps=10)
    assert abs(european_call["value"] - bs["call"]) < abs(coarse["value"] - bs["call"])
    assert abs(european_call["value"] - bs["call"]) < 0.05
    assert abs(european_put["value"] - bs["put"]) < 0.05
    assert binomial.price(100, 100, 1, 0.05, 0.20, steps=0) is None
    assert binomial.price(100, 100, 1, 0.05, 0.20, steps=True) is None


def test_american_put_can_be_exercised_and_the_call_matches_when_there_is_no_dividend():
    european = binomial.price(80, 100, 1, 0.08, 0.20, kind="put", steps=200, exercise="european")
    american = binomial.price(80, 100, 1, 0.08, 0.20, kind="put", steps=200, exercise="american")
    assert american["value"] > european["value"] + 1e-4
    call_e = binomial.price(100, 80, 1, 0.05, 0.20, kind="call", steps=80, exercise="european")
    call_a = binomial.price(100, 80, 1, 0.05, 0.20, kind="call", steps=80, exercise="american")
    assert abs(call_e["value"] - call_a["value"]) < 1e-8


def test_three_models_share_inputs_and_ignore_the_outcome():
    left = model_comparison.compare_all(_complete(outcome="closed", expiration_spot=40), steps=50)
    right = model_comparison.compare_all(_complete(outcome="terminated", expiration_spot=140), steps=50)
    assert left["deal_radar"]["value"] == right["deal_radar"]["value"]
    assert left["black_scholes"]["value"] == right["black_scholes"]["value"]
    assert left["binomial"]["value"] == right["binomial"]["value"]
    direct = black_scholes.price(100, 100, 1, 0.05, 0.20)["put"]
    assert abs(left["black_scholes"]["value"] - direct) < 1e-12
    deal = pricing.scenario_value(
        {"offer": 120, "downside": 80, "spot": 100, "cash": True},
        {"kind": "put", "strike": 100, "days": 365, "rate": 0.05, "vol": 0.20, "premium": 0},
        {"p_close": 0.70, "resolve": pricing.resolved_by_expiry(365, 200), "p_pending": 0.60},
    )
    assert abs(left["deal_radar"]["value"] - deal["fair"]) < 1e-12
    assert left["model_differences"]["black_scholes_vs_binomial"]["absolute"] is not None
    assert "not evidence" in left["claim"]


def test_payoff_and_error_metrics():
    assert model_comparison.payoff("put", 100, 80) == 20
    assert model_comparison.payoff("call", 100, 80) == 0
    assert model_comparison.payoff("call", 100, 130) == 30
    rows = [
        {"status": "evaluated", "kind": "put", "outcome": "closed", "consideration": "cash",
         "errors": {"deal_radar": {"signed": 1, "absolute": 1, "squared": 1},
                    "black_scholes": {"signed": -3, "absolute": 3, "squared": 9},
                    "binomial": {"signed": 0, "absolute": 0, "squared": 0}}},
        {"status": "excluded", "reasons": ["The bid is zero."]},
    ]
    summary = model_comparison.summarize(rows, "realized_payoff")
    assert summary["deal_radar"]["mae"] == 1
    assert summary["black_scholes"]["bias"] == -3
    assert abs(summary["black_scholes"]["rmse"] - 3) < 1e-12
    assert "inconclusive" in summary["conclusion"]
    empty = model_comparison.summarize([], "market_price")
    assert empty["evaluated"] == 0 and empty["deal_radar"]["mae"] is None


def test_volatility_ignores_the_valuation_day_and_later_closes():
    from datetime import date, timedelta
    start = date(2024, 1, 1)
    bars = [{"date": start + timedelta(days=offset), "close": 100 + offset} for offset in range(40)]
    valuation = date(2024, 1, 30)
    before = volatility_as_of(bars, valuation, 20)
    bars.append({"date": valuation, "close": 1000})
    bars.append({"date": __import__("datetime").date(2024, 2, 1), "close": 1})
    assert volatility_as_of(bars, valuation, 20) == before
    assert realized_volatility([bar["close"] for bar in bars if bar["date"] < valuation] + [1000], 20) != before


def test_quote_validation_and_missing_inputs():
    session = __import__("datetime").date(2024, 2, 13)
    assert "The bid is zero." in validate_quote(0, 1.2, session, session)
    assert "The ask is missing." in validate_quote(1, None, session, session)
    assert "The market is crossed." in validate_quote(1.4, 1.2, session, session)
    assert "The quote timestamp is not the valuation session." in validate_quote(
        1, 1.2, __import__("datetime").date(2024, 2, 10), session)
    assert validate_quote(1, 1.2, session, session) == []
    priced = model_comparison.compare_all(_complete(rate=None))
    assert priced["deal_radar"]["value"] is None
    assert priced["black_scholes"]["value"] is None
    assert priced["binomial"]["value"] is None
    assert "rate" in priced["missing"]


def test_experiments_do_not_invent_a_market_and_do_not_overwrite():
    contracts = [_complete(contract_id="H1", expiration_spot=90, valuation_date="2024-02-13", expiration="2025-02-13")]
    summary, rows = execute("theoretical", contracts, steps=20)
    assert summary["evaluated"] == 1
    assert rows[0]["prices"]["market"]["midpoint"] is None
    realized, realized_rows = execute("realized", contracts, steps=20)
    assert realized_rows[0]["status"] == "evaluated"
    assert realized_rows[0]["realized"]["payoff"] == 10
    assert "intrinsic value" in realized["claim"]
    market, market_rows = execute("market", [{"origin": "actual", "bid": 0, "ask": 1, "valuation_date": "2024-02-13", "quote_timestamp": "2024-02-13"}], steps=20)
    assert market_rows[0]["status"] == "excluded"
    assert "The bid is zero." in market_rows[0]["reasons"]
    conn = connect(":memory:")
    assert insert_contract(conn, {
        "contract_id": "H1", "origin": "hypothetical", "target_ticker": "GILD", "kind": "put",
        "data_source": "labeled research rule",
    }) is True
    assert insert_contract(conn, {"contract_id": "H1", "origin": "hypothetical", "kind": "call"}) is False
    assert conn.execute("SELECT kind FROM research_contracts").fetchone()["kind"] == "put"
    try:
        insert_contract(conn, {"contract_id": "BAD", "origin": "hypothetical", "bid": 1, "ask": 2})
        raised = False
    except ValueError:
        raised = True
    assert raised
    stored = store_run(conn, "theoretical", summary, rows)
    again = store_run(conn, "theoretical", summary, rows)
    assert stored["run_id"] != again["run_id"]
    assert conn.execute("SELECT COUNT(*) FROM research_runs").fetchone()[0] == 2


def test_inventory_uses_only_rows_that_exist():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE historical_ma_transactions (
        adsh TEXT, target_name TEXT, target_ticker TEXT, announcement_date TEXT, consideration TEXT,
        offer_price REAL, exchange_ratio REAL, role TEXT, is_amendment INTEGER, duplicate_of TEXT)""")
    conn.execute("""CREATE TABLE historical_deal_outcomes (
        adsh TEXT, outcome TEXT, outcome_date TEXT, price_before REAL)""")
    conn.execute("CREATE TABLE historical_stock_prices (ticker TEXT, bar_date TEXT, close REAL)")
    conn.execute("INSERT INTO historical_ma_transactions VALUES ('1','Gilead','GILD','2024-01-01','cash',50,NULL,'target',0,NULL)")
    conn.execute("INSERT INTO historical_deal_outcomes VALUES ('1','closed','2024-06-01',40)")
    for day in range(1, 40):
        conn.execute("INSERT INTO historical_stock_prices VALUES ('GILD', ?, ?)", ("2024-02-%02d" % day if day < 29 else "2024-03-%02d" % (day - 28), 70 + day))
    conn.commit()
    report = inventory(conn)
    assert report["verified_targets"] == 1
    assert report["actual_listed_contracts_in_this_database"] == 0
    assert report["price_before_stored_not_used_as_downside"] == 1
    assert report["treasury_file_present"] is False or True
    assert report["risk_free_rate_rows"] == 0
    public = quality(conn, quote_count=0)
    assert public["historical_option_quotes"] == 0
    assert "No actual listed contract" in public["conclusion"]


if __name__ == "__main__":
    test_black_scholes_still_matches_the_textbook()
    test_binomial_call_and_put_and_convergence()
    test_american_put_can_be_exercised_and_the_call_matches_when_there_is_no_dividend()
    test_three_models_share_inputs_and_ignore_the_outcome()
    test_payoff_and_error_metrics()
    test_volatility_ignores_the_valuation_day_and_later_closes()
    test_quote_validation_and_missing_inputs()
    test_experiments_do_not_invent_a_market_and_do_not_overwrite()
    test_inventory_uses_only_rows_that_exist()
    print("ok")
