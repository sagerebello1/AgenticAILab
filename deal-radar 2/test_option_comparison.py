"""Option-model comparison. No network, and no fabricated historical quotes."""
import json
import math
import sqlite3
from datetime import date, timedelta

import black_scholes
import option_comparison
import pricing
from historical import option_backtest
from historical.option_chain_store import init as init_quotes, insert_quote
from historical.option_comparison_store import init as init_results


def _cash(**over):
    row = {
        "kind": "put",
        "spot": 50.0,
        "strike": 40.0,
        "days": 90,
        "rate": 0.045,
        "volatility": 0.35,
        "downside": 32.0,
        "days_to_close": 120,
        "consideration": "cash",
        "acquisition_price": 60.0,
        "p_close": 0.70,
        "p_pending": 0.60,
        "bid": 0.30,
        "ask": 0.50,
        "sources": {
            "spot": "test-stock-close",
            "volatility": "test-assumption",
            "rate": "test-assumption",
            "bid": "test-quote",
            "ask": "test-quote",
            "downside": "test-assumption",
        },
    }
    row.update(over)
    return row


def test_black_scholes_call_and_put_match_the_textbook():
    call = option_comparison.compare(_cash(kind="call", spot=100, strike=100, days=365, rate=0.05, volatility=0.20,
                                            downside=80, acquisition_price=120, bid=10, ask=11))
    put = option_comparison.compare(_cash(kind="put", spot=100, strike=100, days=365, rate=0.05, volatility=0.20,
                                           downside=80, acquisition_price=120, bid=5, ask=6))
    direct = black_scholes.price(100, 100, 1, 0.05, 0.20)
    assert abs(call["black_scholes"]["value"] - 10.450583572185565) < 1e-9
    assert abs(put["black_scholes"]["value"] - 5.573526022256971) < 1e-9
    assert abs(call["black_scholes"]["value"] - direct["call"]) < 1e-12
    assert abs(put["black_scholes"]["value"] - direct["put"]) < 1e-12
    assert call["shared_inputs"]["years"] == 1


def test_expired_contract_uses_the_discounted_intrinsic_value():
    priced = option_comparison.compare(_cash(kind="call", spot=110, strike=100, days=0, volatility=0.20))
    assert priced["black_scholes"]["value"] == 10
    assert priced["deal_radar"]["value"] is not None
    worthless = option_comparison.compare(_cash(kind="put", spot=110, strike=100, days=0))
    assert worthless["black_scholes"]["value"] == 0


def test_invalid_inputs_do_not_invent_a_price():
    priced = option_comparison.compare(_cash(kind="straddle", spot=-1, volatility=-0.2, days=-5))
    assert priced["black_scholes"]["value"] is None
    assert priced["deal_radar"]["value"] is None
    assert "kind" in priced["missing"]
    assert "spot" in priced["missing"]
    assert "volatility" in priced["missing"]
    assert "days" in priced["missing"]


def test_weights_sum_to_one_for_cash_and_the_pending_level_is_a_blend():
    priced = option_comparison.compare(_cash())
    weights = priced["deal_radar"]["weights"]
    assert abs(weights["sum"] - 1) < 1e-12
    assert abs(weights["close"] + weights["fail"] + weights["pending"] - 1) < 1e-12
    expected_stock = 0.60 * 60 + 0.40 * 32
    assert abs(priced["deal_radar"]["pending_stock"] - expected_stock) < 1e-12
    direct = pricing.scenario_value(
        {"offer": 60, "downside": 32, "spot": 50, "cash": True},
        {"kind": "put", "strike": 40, "days": 90, "rate": 0.045, "vol": 0.35, "premium": 0.40},
        {"p_close": 0.70, "resolve": pricing.resolved_by_expiry(90, 120), "p_pending": 0.60},
    )
    assert abs(priced["deal_radar"]["value"] - direct["fair"]) < 1e-12
    assert priced["deal_radar"]["close_volatility"] == pricing.VOL_PINNED_CASH


def test_pending_weight_is_not_the_pending_probability():
    early = option_comparison.compare(_cash(days=30, days_to_close=180))
    assert abs(early["deal_radar"]["resolve"] - 0.03) < 1e-12
    assert abs(early["deal_radar"]["weights"]["pending"] - 0.97) < 1e-12
    higher = option_comparison.compare(_cash(days=30, days_to_close=180, p_pending=0.95))
    assert early["black_scholes"]["value"] == higher["black_scholes"]["value"]
    assert early["deal_radar"]["value"] != higher["deal_radar"]["value"]
    assert "termination probability" in " ".join(option_comparison.sensitivity(_cash())["notes"])


def test_stock_deal_uses_the_exchange_level_and_not_the_cash_volatility():
    priced = option_comparison.compare(_cash(
        consideration="stock", acquisition_price=None, exchange_ratio=0.5, acquirer_price=80))
    assert priced["acquisition_level"] == 40
    assert priced["deal_radar"]["close_volatility"] == 0.35 * pricing.STOCK_DEAL_VOL_FACTOR
    assert priced["deal_radar"]["close_volatility"] != pricing.VOL_PINNED_CASH
    direct = pricing.scenario_value(
        {"offer": 40, "downside": 32, "spot": 50, "cash": False},
        {"kind": "put", "strike": 40, "days": 90, "rate": 0.045, "vol": 0.35, "premium": 0.40},
        {"p_close": 0.70, "resolve": priced["deal_radar"]["resolve"], "p_pending": 0.60},
    )
    assert abs(priced["deal_radar"]["value"] - direct["fair"]) < 1e-12


def test_otm_put_errors_use_the_same_contract_and_the_midpoint():
    priced = option_comparison.compare(_cash())
    assert priced["otm"] is True
    assert priced["bucket"] == "otm"
    assert priced["market"]["midpoint"] == 0.40
    assert priced["errors"]["deal_radar_absolute"] == abs(priced["deal_radar"]["value"] - 0.40)
    assert priced["errors"]["black_scholes_absolute"] == abs(priced["black_scholes"]["value"] - 0.40)
    assert priced["shared_inputs"]["spot"] == 50
    assert priced["shared_inputs"]["strike"] == 40
    assert priced["shared_inputs"]["volatility"] == 0.35
    assert set(priced) >= {"deal_radar", "black_scholes", "market", "errors", "provenance", "missing"}


def test_missing_quote_leaves_the_error_empty():
    priced = option_comparison.compare(_cash(bid=None, ask=None))
    assert priced["deal_radar"]["value"] is not None
    assert priced["black_scholes"]["value"] is not None
    assert priced["market"]["midpoint"] is None
    assert priced["errors"]["deal_radar_absolute"] is None
    assert priced["errors"]["smaller_absolute_error"] is None


def test_missing_downside_prices_black_scholes_only():
    priced = option_comparison.compare(_cash(downside=None))
    assert priced["black_scholes"]["value"] is not None
    assert priced["deal_radar"]["value"] is None
    assert "downside" in priced["missing"]


def test_a_separate_failure_probability_is_not_applied():
    base = option_comparison.compare(_cash())
    altered = option_comparison.compare(_cash(p_fail=0.01))
    assert altered["deal_radar"]["value"] == base["deal_radar"]["value"]
    assert any("failure probability" in note for note in altered["notes"])


def _database():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE historical_ma_transactions (
        adsh TEXT PRIMARY KEY, target_ticker TEXT, announcement_date TEXT,
        consideration TEXT, offer_price REAL, exchange_ratio REAL,
        role TEXT, is_amendment INTEGER, duplicate_of TEXT)""")
    conn.execute("""CREATE TABLE historical_stock_prices (
        ticker TEXT, bar_date TEXT, close REAL, source TEXT)""")
    init_quotes(conn)
    init_results(conn)
    return conn


def _closes(conn, ticker, start, count, value=50.0):
    day = start
    for offset in range(count):
        conn.execute(
            "INSERT INTO historical_stock_prices VALUES (?, ?, ?, 'test')",
            (ticker, (day + timedelta(days=offset)).isoformat(), value + (offset % 5) * 0.4),
        )
    conn.commit()


def _context(conn, ticker, known_on, **fields):
    row = {
        "downside": 32.0, "downside_source": "test-assumption",
        "rate": 0.045, "rate_source": "test-assumption",
        "days_to_close": 120, "days_to_close_source": "test-assumption",
        "p_close": 0.70, "p_close_source": "test-assumption",
        "p_pending": 0.60, "p_pending_source": "test-assumption",
        "acquirer_price": None, "acquirer_price_source": None,
    }
    row.update(fields)
    conn.execute(
        """INSERT INTO option_valuation_context (
               ticker, known_on, downside, downside_source, rate, rate_source,
               days_to_close, days_to_close_source, p_close, p_close_source,
               p_pending, p_pending_source, acquirer_price, acquirer_price_source, source
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'test')""",
        (ticker, known_on, row["downside"], row["downside_source"], row["rate"], row["rate_source"],
         row["days_to_close"], row["days_to_close_source"], row["p_close"], row["p_close_source"],
         row["p_pending"], row["p_pending_source"], row["acquirer_price"], row["acquirer_price_source"]),
    )
    conn.commit()


def test_a_complete_stored_quote_is_reproducible_and_a_repeat_does_not_overwrite():
    conn = _database()
    _closes(conn, "ABC", date(2024, 1, 1), 45)
    conn.execute(
        "INSERT INTO historical_stock_prices VALUES ('ABC', '2024-02-15', 50.0, 'test')"
    )
    conn.execute(
        """INSERT INTO historical_ma_transactions VALUES
           ('0001', 'ABC', '2024-02-01', 'cash', 60.0, NULL, 'target', 0, NULL)"""
    )
    conn.commit()
    _context(conn, "ABC", "2024-02-01")
    insert_quote(conn, {
        "contract_symbol": "ABC240510P00040000", "ticker": "ABC", "kind": "put",
        "strike": 40, "expiration": "2024-05-10", "bid": 0.30, "ask": 0.50,
        "implied_volatility": 9.9, "collected_at": "2024-02-15", "source": "test-quote",
    })
    first = option_backtest.run(conn)
    assert first["evaluated"] == 1
    assert first["quotes"] == 1
    stored = conn.execute("SELECT * FROM option_comparison_results").fetchone()
    again = option_comparison.compare(json.loads(stored["inputs_json"]))
    assert abs(again["deal_radar"]["value"] - stored["deal_radar_value"]) < 1e-12
    assert abs(again["black_scholes"]["value"] - stored["black_scholes_value"]) < 1e-12
    assert stored["volatility_source"] == "realized-close-to-close-20"
    assert stored["volatility"] != 9.9
    original = stored["deal_radar_value"]
    second = option_backtest.run(conn)
    assert second["stored_rows"] == 0
    assert conn.execute("SELECT deal_radar_value FROM option_comparison_results").fetchone()[0] == original
    conn.execute("UPDATE option_valuation_context SET downside=20 WHERE ticker='ABC'")
    conn.commit()
    option_backtest.run(conn)
    values = [row[0] for row in conn.execute(
        "SELECT deal_radar_value FROM option_comparison_results ORDER BY id")]
    assert values[0] == original
    assert values[1] is not None and values[1] != original


def test_missing_quotes_and_future_information_are_excluded():
    conn = _database()
    summary, _rows = option_backtest.assess_database(conn)
    assert summary["evaluated"] == 0
    assert "no rows" in summary["reason"]

    _closes(conn, "ABC", date(2024, 1, 1), 45)
    conn.execute("INSERT INTO historical_stock_prices VALUES ('ABC', '2024-02-15', 50.0, 'test')")
    conn.execute(
        """INSERT INTO historical_ma_transactions VALUES
           ('0001', 'ABC', '2024-02-20', 'cash', 60.0, NULL, 'target', 0, NULL)"""
    )
    conn.commit()
    _context(conn, "ABC", "2024-03-01")
    insert_quote(conn, {
        "contract_symbol": "EARLY", "ticker": "ABC", "kind": "put", "strike": 40,
        "expiration": "2024-05-10", "bid": 0.30, "ask": 0.50,
        "collected_at": "2024-02-15", "source": "test-quote",
    })
    early = option_backtest.assess_quote(conn, conn.execute(
        "SELECT * FROM option_chain_quotes WHERE contract_symbol='EARLY'").fetchone())
    assert early["status"] == "excluded"
    assert any("terms" in reason for reason in early["reasons"])
    assert any("known_on" in reason or "downside" in reason for reason in early["reasons"])

    insert_quote(conn, {
        "contract_symbol": "NOASK", "ticker": "ABC", "kind": "put", "strike": 40,
        "expiration": "2024-05-10", "bid": 0.30, "ask": None,
        "collected_at": "2024-02-15", "source": "test-quote",
    })
    missing = option_backtest.assess_quote(conn, conn.execute(
        "SELECT * FROM option_chain_quotes WHERE contract_symbol='NOASK'").fetchone())
    assert missing["status"] == "excluded"
    assert missing["deal_radar_value"] is None
    assert any("ask" in reason for reason in missing["reasons"])


def test_a_later_close_is_not_used_in_realized_volatility():
    before = [50 + (offset % 5) * 0.4 for offset in range(21)]
    after = before + [500.0]
    assert option_backtest.realized_volatility(before) == option_backtest.realized_volatility(after[:-1])
    assert option_backtest.realized_volatility(before[:10]) is None
    vol = option_backtest.realized_volatility(before)
    assert vol is not None and vol != 500


def test_aggregate_of_no_contracts_does_not_declare_a_winner():
    empty = option_comparison.aggregate([])
    assert empty["evaluated"] == 0
    assert empty["deal_radar_closer_share"] is None
    assert empty["conclusion"].startswith("No historical")
    scored = option_comparison.aggregate([
        {"status": "evaluated", "kind": "put", "bucket": "otm", "consideration": "cash",
         "deal_radar_absolute": 0.2, "black_scholes_absolute": 0.4,
         "deal_radar_percent": 0.5, "black_scholes_percent": 1.0,
         "smaller_absolute_error": "deal_radar"},
        {"status": "excluded", "reasons": ["The historical bid or ask is missing."]},
    ])
    assert scored["evaluated"] == 1
    assert scored["excluded"] == 1
    assert scored["closer_absolute_error"]["deal_radar"] == 1
    assert abs(scored["deal_radar"]["mae"] - 0.2) < 1e-12
    assert abs(scored["deal_radar"]["rmse"] - 0.2) < 1e-12
    assert scored["by_consideration"]["cash"]["count"] == 1


def test_sensitivity_holds_the_market_quote_fixed():
    report = option_comparison.sensitivity(_cash())
    for sweep in report["sweeps"]:
        assert sweep["assumption"] not in ("spot", "strike", "bid", "ask")
        for point in sweep["points"]:
            if point["market_midpoint"] is not None:
                assert point["market_midpoint"] == 0.40
    close = next(sweep for sweep in report["sweeps"] if sweep["assumption"] == "p_close")
    assert close["points"][0]["black_scholes"] == close["points"][-1]["black_scholes"]
    assert close["points"][0]["deal_radar"] != close["points"][-1]["deal_radar"]


def test_modules_do_not_fetch_a_chain():
    for module in (option_comparison, option_backtest):
        text = open(module.__file__, encoding="utf-8").read()
        assert "yfinance" not in text
        assert "query1.finance.yahoo.com" not in text
        assert "query2.finance.yahoo.com" not in text


if __name__ == "__main__":
    test_black_scholes_call_and_put_match_the_textbook()
    test_expired_contract_uses_the_discounted_intrinsic_value()
    test_invalid_inputs_do_not_invent_a_price()
    test_weights_sum_to_one_for_cash_and_the_pending_level_is_a_blend()
    test_pending_weight_is_not_the_pending_probability()
    test_stock_deal_uses_the_exchange_level_and_not_the_cash_volatility()
    test_otm_put_errors_use_the_same_contract_and_the_midpoint()
    test_missing_quote_leaves_the_error_empty()
    test_missing_downside_prices_black_scholes_only()
    test_a_separate_failure_probability_is_not_applied()
    test_a_complete_stored_quote_is_reproducible_and_a_repeat_does_not_overwrite()
    test_missing_quotes_and_future_information_are_excluded()
    test_a_later_close_is_not_used_in_realized_volatility()
    test_aggregate_of_no_contracts_does_not_declare_a_winner()
    test_sensitivity_holds_the_market_quote_fixed()
    test_modules_do_not_fetch_a_chain()
    print("ok")
