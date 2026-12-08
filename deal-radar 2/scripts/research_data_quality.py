"""Write the three-model data availability report from the filings database.

The filings database is opened read-only. No contract and no quote is created.
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from historical import option_backtest, research_backtest

REPORT = os.path.join(HERE, "reports", "three_model_data_quality.md")


def main():
    quotes = option_backtest.open_quotes()
    count = 0
    if quotes is not None:
        count = quotes.execute("SELECT COUNT(*) FROM option_chain_quotes").fetchone()[0]
        quotes.close()
    before = os.path.getmtime(option_backtest.DEFAULT_DATABASE)
    report = research_backtest.quality(quote_count=count)
    if os.path.getmtime(option_backtest.DEFAULT_DATABASE) != before:
        raise SystemExit("The filings database changed while the report was read.")
    lines = [
        "# Three-model data availability",
        "",
        "Counted from the local filings database and the option-quote file. No contract was created, and no quote was filled in.",
        "",
        "| Measure | Count |",
        "| --- | ---: |",
        "| Verified acquisition targets | %d |" % report.get("verified_targets", 0),
        "| Distinct target tickers | %d |" % report.get("distinct_tickers", 0),
        "| Cash terms with an offer | %d |" % report.get("cash_terms", 0),
        "| Stock terms with a ratio | %d |" % report.get("stock_terms", 0),
        "| Mixed terms with both pieces | %d |" % report.get("mixed_terms", 0),
        "| Closed, as later recorded | %d |" % report.get("outcome_closed", 0),
        "| Terminated, as later recorded | %d |" % report.get("outcome_terminated", 0),
        "| Unresolved | %d |" % report.get("outcome_unresolved", 0),
        "| Outcome date stored | %d |" % report.get("outcome_date_stored", 0),
        "| A stock session after the announcement | %d |" % report.get("valuation_session_after_announcement", 0),
        "| That session also has 20 earlier closes | %d |" % report.get("twenty_closes_before_that_session", 0),
        "| Terms plus that price history | %d |" % report.get("skeleton_for_a_hypothetical_contract", 0),
        "| Actual listed option contracts | %d |" % report.get("actual_listed_contracts_in_this_database", 0),
        "| Historical option quotes | %d |" % report.get("historical_option_quotes", 0),
        "| Research contracts stored | %d |" % report.get("research_contracts", 0),
        "| Risk-free rate rows | %d |" % report.get("risk_free_rate_rows", 0),
        "",
        report.get("conclusion") or "",
        "",
        "## Still missing before any contract can be scored",
        "",
    ]
    for item in report.get("missing_for_a_scored_contract") or []:
        lines.append("- " + item)
    lines.extend([
        "",
        "Stock prices already stored came from %s." % report.get("stock_price_source", "the local price table"),
        "A Treasury file is on disk: %s." % ("yes" if report.get("treasury_file_present") else "no"),
        "",
        "Experiment A, the theoretical comparison, needs a labeled contract and the pricing inputs. Experiment B, the realized payoff, also needs the stock close on the expiration date. Experiment C, the market comparison, needs a valid historical bid and ask. Experiment C cannot run on this database today.",
        "",
    ])
    text = "\n".join(lines)
    with open(REPORT, "w", encoding="utf-8") as handle:
        handle.write(text)
    print(text)


if __name__ == "__main__":
    main()
