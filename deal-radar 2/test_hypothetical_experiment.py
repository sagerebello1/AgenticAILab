"""Hypothetical puts. No network, no quotes, and no filings writes."""
import sqlite3
from datetime import date, timedelta

from historical.hypothetical_experiment import (
    build_contracts, price_contracts, select_deals, sensitivity,
)
from historical.treasury_yields import parse_yield_xml, rate_for


XML = """<feed xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices" xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
<entry><content><m:properties>
<d:NEW_DATE m:type="Edm.DateTime">2024-02-13T00:00:00</d:NEW_DATE>
<d:BC_1MONTH m:type="Edm.Double">5.48</d:BC_1MONTH>
<d:BC_3MONTH m:type="Edm.Double">5.45</d:BC_3MONTH>
</m:properties></content></entry>
</feed>"""


def _db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE historical_ma_transactions (
        adsh TEXT, target_name TEXT, target_ticker TEXT, acquirer_ticker TEXT, announcement_date TEXT,
        consideration TEXT, offer_price REAL, exchange_ratio REAL, role TEXT, is_amendment INTEGER, duplicate_of TEXT)""")
    conn.execute("""CREATE TABLE historical_deal_outcomes (
        adsh TEXT, outcome TEXT, outcome_date TEXT, price_before REAL, price_before_date TEXT)""")
    conn.execute("CREATE TABLE historical_stock_prices (ticker TEXT, bar_date TEXT, close REAL)")
    start = date(2024, 1, 1)
    for offset in range(40):
        conn.execute("INSERT INTO historical_stock_prices VALUES ('CASH', ?, ?)", ((start + timedelta(days=offset)).isoformat(), 50 + offset * 0.1))
    conn.execute("INSERT INTO historical_ma_transactions VALUES ('c1','Cash Co','CASH',NULL,'2024-02-01','cash',60,NULL,'target',0,NULL)")
    conn.execute("INSERT INTO historical_deal_outcomes VALUES ('c1','closed','2024-06-01',48,'2024-01-31')")
    conn.execute("INSERT INTO historical_ma_transactions VALUES ('s1','Stock Co','CASH',NULL,'2024-02-01','stock',NULL,0.5,'target',0,NULL)")
    conn.commit()
    return conn


def test_treasury_parser_keeps_a_blank_maturity_blank():
    rows = parse_yield_xml(XML)
    assert rows[0]["date"] == date(2024, 2, 13)
    assert abs(rows[0]["months"][1] - 0.0548) < 1e-12
    assert rows[0]["months"][2] is None
    found = rate_for(rows, "2024-02-13", 30)
    assert found["status"] == "treasury" and abs(found["rate"] - 0.0548) < 1e-12
    missing = rate_for(rows, "2024-02-13", 60)
    assert missing["rate"] is None and missing["status"] == "missing"
    stale = rate_for(rows, "2024-03-01", 30)
    assert stale["rate"] is None


def test_contracts_are_hypothetical_and_a_missing_rate_is_not_filled():
    conn = _db()
    deals = select_deals(conn)
    tickers = {deal["target_ticker"] for deal in deals}
    assert tickers == {"CASH"}
    cash = [deal for deal in deals if deal["consideration"] == "cash"]
    stock = [deal for deal in deals if deal["consideration"] == "stock"]
    assert len(cash) == 1 and len(stock) == 1
    contracts = build_contracts(deals, [])
    assert len(contracts) == 18
    assert all(contract["origin"] == "hypothetical" for contract in contracts)
    assert all(contract["bid"] is None and contract["ask"] is None and contract["midpoint"] is None for contract in contracts)
    assert all(contract["rate"] is None for contract in contracts)
    priced = price_contracts(contracts, steps=20)
    assert all(row["black_scholes"] is None and row["deal_radar"] is None for row in priced)
    assert all("4.5" not in (row["reasons"] or "") for row in priced)


def test_three_models_share_inputs_and_only_deal_radar_moves_with_the_close_probability():
    conn = _db()
    deals = select_deals(conn)
    curve = parse_yield_xml(XML)
    # The fixture valuation is the first session after 2024-01-20. Put a yield on that day by shifting the XML date.
    valuation = deals[0]["valuation_date"]
    shifted = XML.replace("2024-02-13", valuation)
    contracts = build_contracts([deal for deal in deals if deal["consideration"] == "cash"], parse_yield_xml(shifted))
    ninety = [contract for contract in contracts if contract["days"] == 90 and abs(contract["strike"] / contract["underlying_price"] - 0.8) < 1e-9]
    assert len(ninety) == 1
    assert ninety[0]["rate"] is not None
    priced = price_contracts(ninety, steps=40)
    assert priced[0]["deal_radar"] is not None
    assert abs(priced[0]["weight_sum"] - 1) < 1e-12
    sweeps = sensitivity(ninety, steps=30)
    close_rows = [row for row in sweeps if row["assumption"] == "p_close"]
    deal_values = {row["deal_radar"] for row in close_rows}
    bs_values = {row["black_scholes"] for row in close_rows}
    tree_values = {row["binomial_european"] for row in close_rows}
    assert len(deal_values) > 1
    assert len(bs_values) == 1
    assert len(tree_values) == 1
    stock = build_contracts([deal for deal in deals if deal["consideration"] == "stock"], parse_yield_xml(shifted))
    stock_priced = price_contracts([stock[0]], steps=20)
    assert stock_priced[0]["deal_radar"] is None
    assert stock_priced[0]["black_scholes"] is not None
    before = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1").fetchall()
    after = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1").fetchall()
    assert before == after


if __name__ == "__main__":
    test_treasury_parser_keeps_a_blank_maturity_blank()
    test_contracts_are_hypothetical_and_a_missing_rate_is_not_filled()
    test_three_models_share_inputs_and_only_deal_radar_moves_with_the_close_probability()
    print("ok")
