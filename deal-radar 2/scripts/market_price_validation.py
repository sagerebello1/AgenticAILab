"""Score retrieved option quotes against the three models.

Quotes come from the public DoltHub option_chain query written beside this
script's output. No quote is filled in when that query returns nothing.
Assumptions are the pre-specified experiment settings.
"""
import csv
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from historical import option_backtest
from historical.hypothetical_experiment import select_deals
from historical.market_validation import evaluate_quote, metrics
from historical.research_prepare import _day
from historical.treasury_yields import FEED, parse_yield_xml

OUT = os.path.join(HERE, "reports", "market_validation")
SQL = (
    "SELECT expiration, strike, call_put, bid, ask FROM option_chain "
    "WHERE act_symbol='GILD' AND date='2026-02-24' AND call_put='Put' "
    "AND strike>=110 AND strike<=147 ORDER BY strike DESC LIMIT 20"
)


def _curl(url, timeout):
    completed = subprocess.run(["/usr/bin/curl", "-sS", "-m", str(timeout), "-A", "DealRadar research", url] if "?" in url else
                               ["/usr/bin/curl", "-sS", "-m", str(timeout), "-G", url, "--data-urlencode", "q=" + SQL],
                               capture_output=True)
    if completed.returncode != 0:
        raise SystemExit(completed.stderr.decode()[:300])
    return completed.stdout


def _bars(conn, ticker):
    rows = []
    for row in conn.execute(
        "SELECT bar_date, close FROM historical_stock_prices WHERE ticker=? AND close>0 ORDER BY bar_date",
        (ticker,),
    ):
        day = _day(row["bar_date"])
        if day is None:
            continue
        if rows and rows[-1][0] == day:
            continue
        rows.append((day, row["close"]))
    return rows


def main():
    os.makedirs(OUT, exist_ok=True)
    raw = _curl("https://www.dolthub.com/api/v1alpha1/post-no-preference/options/master", 45)
    payload = json.loads(raw)
    quotes = payload.get("rows") or []
    with open(os.path.join(OUT, "gild_2026-02-24_puts.json"), "w", encoding="utf-8") as handle:
        json.dump({"source": "https://www.dolthub.com/api/v1alpha1/post-no-preference/options/master", "sql": SQL, "rows": quotes}, handle, indent=2)
    yields = parse_yield_xml(_curl(FEED % 2026, 40).decode("utf-8", errors="replace"))
    before = os.path.getmtime(option_backtest.DEFAULT_DATABASE)
    conn = option_backtest.open_deals_readonly()
    deals = [deal for deal in select_deals(conn) if deal["target_ticker"] == "GILD" and deal["announcement_date"] == "2026-02-23"]
    bars = _bars(conn, "GILD")
    conn.close()
    if os.path.getmtime(option_backtest.DEFAULT_DATABASE) != before:
        raise SystemExit("The filings database changed.")
    if len(deals) != 1:
        raise SystemExit("Expected the 2026 GILD cash deal.")
    deal = deals[0]
    scored = []
    for index, quote in enumerate(quotes, start=1):
        quote = dict(quote)
        quote["contract_id"] = "GILD-2026-02-24-%s-%s-%02d" % (quote["call_put"], quote["strike"], index)
        quote["valuation_date"] = "2026-02-24"
        quote["kind"] = quote["call_put"]
        quote["data_source"] = "DoltHub post-no-preference/options option_chain"
        scored.append(evaluate_quote(quote, deal, bars, yields))
    summary = metrics(scored)
    fields = ["contract_id", "status", "kind", "consideration", "expiration", "strike", "bid", "ask", "midpoint", "deal_radar", "black_scholes", "binomial", "deal_radar_signed", "black_scholes_signed", "binomial_signed", "reasons"]
    with open(os.path.join(OUT, "scored_quotes.csv"), "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for quote, row in zip(quotes, scored):
            flat = dict(row)
            flat["reasons"] = "; ".join(row.get("reasons") or [])
            flat["expiration"] = quote.get("expiration")
            flat["strike"] = quote.get("strike")
            flat["bid"] = quote.get("bid")
            flat["ask"] = quote.get("ask")
            errors = row.get("errors") or {}
            for model in ("deal_radar", "black_scholes", "binomial"):
                cell = errors.get(model) or {}
                flat[model + "_signed"] = cell.get("signed")
            writer.writerow(flat)
    with open(os.path.join(OUT, "metrics.json"), "w", encoding="utf-8") as handle:
        json.dump({"summary": summary, "evaluated_rows": [row for row in scored if row["status"] == "evaluated"]}, handle, indent=2)
    print(json.dumps(summary, indent=2))
    print("quotes", len(quotes), "evaluated", summary["evaluated"], "excluded", summary["excluded"])


if __name__ == "__main__":
    main()
