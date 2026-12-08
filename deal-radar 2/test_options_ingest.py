"""Historical option ingestion. No network, and no writes to the filings database."""
import sqlite3
from datetime import date

from historical import option_backtest
from historical.options_ingest import (
    connect_quotes, parse_provider_body, pilot_targets, run_pilot, validate_contract,
)


def _deals():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE historical_ma_transactions (
        adsh TEXT PRIMARY KEY, target_ticker TEXT, target_name TEXT, announcement_date TEXT,
        consideration TEXT, offer_price REAL, exchange_ratio REAL,
        role TEXT, is_amendment INTEGER, duplicate_of TEXT)""")
    conn.execute("""CREATE TABLE historical_stock_prices (
        ticker TEXT, bar_date TEXT, close REAL, source TEXT)""")
    conn.execute(
        """INSERT INTO historical_ma_transactions VALUES
           ('1','GILD','Gilead','2024-02-12','cash',32.5,NULL,'target',0,NULL),
           ('2','ANSS','Ansys','2024-01-16','stock',NULL,0.345,'target',0,NULL)"""
    )
    conn.execute("INSERT INTO historical_stock_prices VALUES ('GILD','2024-02-13',73.53,'test')")
    conn.commit()
    return conn


def _row(**over):
    row = {
        "provider": "ThetaData",
        "contract_id": "GILD240517P00060000",
        "contract_id_source": "provider",
        "ticker": "GILD",
        "kind": "put",
        "expiration": "2024-05-17",
        "strike": 60,
        "bid": 1.2,
        "ask": 1.4,
        "quote_timestamp": "2024-02-13T17:15:00",
        "source_timestamp": "2024-02-13T16:00:00",
        "underlying_price": 73.53,
        "valuation_date": "2024-02-13",
    }
    row.update(over)
    return row


def test_validation_rejects_bad_quotes_and_keeps_a_real_one():
    assert validate_contract(_row()) == []
    assert "The bid is zero." in validate_contract(_row(bid=0))
    assert "The ask is missing." in validate_contract(_row(ask=None))
    assert "The market is crossed." in validate_contract(_row(bid=1.4, ask=1.2))
    assert "The quote timestamp is not the requested session." in validate_contract(
        _row(quote_timestamp="2024-02-10T17:15:00"))
    assert "The contract expired before the quote date." in validate_contract(_row(expiration="2024-02-01"))
    assert "The bid is negative." in validate_contract(_row(bid=-0.1))


def test_parser_reads_provider_fields_and_does_not_invent_a_price():
    body = b'{"response":[{"symbol":"GILD","expiration":"2024-05-17","strike":60,"right":"put","bid":1.2,"ask":1.4,"created":"2024-02-13T17:15:00"}]}'
    rows = parse_provider_body(body, "application/json", date(2024, 2, 13), "ThetaData")
    assert len(rows) == 1
    assert rows[0]["bid"] == 1.2 and rows[0]["ask"] == 1.4
    assert rows[0]["contract_id_source"].startswith("constructed")
    empty = parse_provider_body(b"not-json", "application/json", date(2024, 2, 13), "ThetaData")
    assert empty == []


def test_pilot_stores_only_valid_provider_rows_and_leaves_the_filings_untouched():
    deals = _deals()
    before = deals.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    quotes = connect_quotes(":memory:")

    def fetch(symbol, session):
        if symbol != "GILD":
            return {"ok": True, "rows": [], "error": None}
        return {"ok": True, "rows": [
            _row(),
            _row(contract_id="ZERO", bid=0, ask=0.2),
            _row(contract_id="CALL", kind="call", strike=80, bid=2, ask=2.2),
        ], "error": None}

    probes = [
        {"provider": "ThetaData", "available": True, "reason": "test"},
        {"provider": "OptionMetrics", "available": False, "reason": "not queried"},
        {"provider": "Cboe DataShop", "available": False, "reason": "not queried"},
    ]
    report = run_pilot(deals, quotes, fetch=fetch, probes=probes, limit=2)
    assert [row["target_ticker"] for row in report["pilot_targets"]] == ["ANSS", "GILD"]
    assert report["contracts_retrieved"] == 3
    assert report["targets_matched"] == 1
    assert report["tickers_with_option_data"] == 1
    assert report["valid_contracts"] == 2
    assert report["valid_otm_puts"] == 1
    assert report["valid_cash"] == 2
    assert report["valid_stock"] == 0
    assert report["excluded"]["The bid is zero."] == 1
    stored = quotes.execute("SELECT COUNT(*) FROM option_chain_quotes").fetchone()[0]
    assert stored == 2
    after = deals.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    assert before == after
    summary = option_backtest.run_separated(deals, quotes)
    assert "option_comparison_runs" not in {row[0] for row in deals.execute("SELECT name FROM sqlite_master")}
    assert summary["quotes"] == 2
    assert summary["evaluated"] == 0


def test_unavailable_provider_stores_nothing():
    deals = _deals()
    quotes = connect_quotes(":memory:")
    probes = [
        {"provider": "ThetaData", "available": False, "reason": "Theta Terminal is not listening."},
        {"provider": "OptionMetrics", "available": False, "reason": "not queried"},
        {"provider": "Cboe DataShop", "available": False, "reason": "not queried"},
    ]
    report = run_pilot(deals, quotes, fetch=None, probes=probes, limit=2)
    assert report["contracts_retrieved"] == 0
    assert report["valid_contracts"] == 0
    assert report["selected_provider"] is None
    assert quotes.execute("SELECT COUNT(*) FROM option_chain_quotes").fetchone()[0] == 0
    assert report["excluded"]["Theta Terminal is not listening."] == 2


def test_pilot_selection_keeps_a_cash_target_and_a_stock_target():
    deals = _deals()
    deals.execute(
        """INSERT INTO historical_ma_transactions VALUES
           ('3','FREE','Whole Earth','2024-02-13','cash',4.875,NULL,'target',0,NULL)"""
    )
    chosen = pilot_targets(deals, 2)
    kinds = {row["consideration"] for row in chosen}
    assert kinds == {"cash", "stock"}


if __name__ == "__main__":
    test_validation_rejects_bad_quotes_and_keeps_a_real_one()
    test_parser_reads_provider_fields_and_does_not_invent_a_price()
    test_pilot_stores_only_valid_provider_rows_and_leaves_the_filings_untouched()
    test_unavailable_provider_stores_nothing()
    test_pilot_selection_keeps_a_cash_target_and_a_stock_target()
    print("ok")
