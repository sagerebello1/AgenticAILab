"""Run the five-target historical option pilot and write the availability report.

The filings database is opened read-only. Quotes, if a provider returns any,
go to data/historical/option_quotes.sqlite.
"""
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from historical import option_backtest
from historical.options_ingest import QUOTE_DATABASE, connect_quotes, probe_providers, run_pilot

REPORT = os.path.join(HERE, "reports", "option_ingest_pilot.md")


def _tables(path):
    conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    try:
        return [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1")]
    finally:
        conn.close()


def _universe(deals):
    row = deals.execute(
        """SELECT COUNT(*) AS deals,
                  COUNT(DISTINCT CASE WHEN target_ticker IS NOT NULL AND target_ticker != '' THEN target_ticker END) AS tickers
           FROM historical_ma_transactions
           WHERE role='target' AND IFNULL(is_amendment,0)=0 AND duplicate_of IS NULL"""
    ).fetchone()
    return row["deals"], row["tickers"]


def _render(report, universe, backtest):
    deals, tickers = universe
    lines = [
        "# Historical option availability",
        "",
        "This pilot asked for option quotes on five verified acquisition targets. It did not invent a bid or an ask, and it did not write to the filings database.",
        "",
        "Verified target filings: %d. Distinct target tickers: %d." % (deals, tickers),
        "",
        "## Providers",
        "",
    ]
    for item in report["providers"]:
        lines.append("- %s: %s" % (item["provider"], item["reason"]))
    lines.extend(["", "## Pilot targets", ""])
    lines.append("| Ticker | Announcement | Terms | Valuation date | Date source | Contracts returned |")
    lines.append("| --- | --- | --- | --- | --- | ---: |")
    for target in report["pilot_targets"]:
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            target["target_ticker"], target["announcement_date"], target["consideration"],
            target.get("valuation_date") or "", target.get("valuation_date_source") or "",
            target.get("retrieved", 0)))
    lines.extend([
        "",
        "## Counts",
        "",
        "| Measure | Count |",
        "| --- | ---: |",
        "| Acquisition targets matched to a returned contract | %d |" % report["targets_matched"],
        "| Target tickers with at least one valid quote | %d |" % report["tickers_with_option_data"],
        "| Contracts retrieved | %d |" % report["contracts_retrieved"],
        "| Valid contracts stored | %d |" % report["valid_contracts"],
        "| Valid out-of-the-money puts | %d |" % report["valid_otm_puts"],
        "| Valid cash-acquisition contracts | %d |" % report["valid_cash"],
        "| Valid stock-acquisition contracts | %d |" % report["valid_stock"],
        "",
        "## Excluded",
        "",
    ])
    if not report["excluded"]:
        lines.append("Nothing was excluded because no contract row was returned.")
    else:
        lines.append("| Reason | Count |")
        lines.append("| --- | ---: |")
        for reason, count in sorted(report["excluded"].items()):
            lines.append("| %s | %d |" % (reason, count))
    lines.extend([
        "",
        "## Backtest",
        "",
        "Evaluated contracts: %s. Excluded quotes: %s." % (backtest.get("evaluated"), backtest.get("excluded")),
        backtest.get("conclusion") or backtest.get("reason") or "",
        "",
        "The filings database tables were unchanged. Comparison rows, if any, are in the option quote database only.",
        "",
    ])
    return "\n".join(lines)


def main():
    deals_path = option_backtest.DEFAULT_DATABASE
    before = _tables(deals_path)
    deals = option_backtest.open_deals_readonly()
    if deals is None:
        raise SystemExit("The filings database is not on this machine.")
    universe = _universe(deals)
    quotes = connect_quotes(QUOTE_DATABASE)
    try:
        report = run_pilot(deals, quotes, fetch=None, probes=probe_providers(), limit=5)
        if report["valid_contracts"]:
            backtest = option_backtest.run_separated(deals, quotes)
        else:
            backtest = option_backtest.assess_separated(deals, quotes)[0]
            backtest["stored"] = False
    finally:
        deals.close()
        quotes.close()
    after = _tables(deals_path)
    if before != after:
        raise SystemExit("The filings database changed: %s" % after)
    text = _render(report, universe, backtest)
    with open(REPORT, "w", encoding="utf-8") as handle:
        handle.write(text)
    print(text)
    print("wrote", REPORT)


if __name__ == "__main__":
    main()
