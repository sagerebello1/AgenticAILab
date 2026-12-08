"""Build the hypothetical put experiment and write its tables and reports.

The filings database is opened read-only. Treasury yields are read from the
public yield-curve feed. A missing yield is left missing.
"""
import csv
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from historical import option_backtest
from historical.hypothetical_experiment import (
    BASE_DAYS_TO_CLOSE, BASE_P_CLOSE, BASE_P_PENDING, CLAIM, build_contracts,
    price_contracts, select_deals, sensitivity, summarize,
)
from historical.treasury_yields import FEED, parse_yield_xml

OUT = os.path.join(HERE, "reports", "hypothetical_puts")
REPORT = os.path.join(HERE, "reports", "hypothetical_put_experiment.md")
QUALITY = os.path.join(HERE, "reports", "hypothetical_put_data_quality.md")


def _fetch(year):
    url = FEED % year
    completed = subprocess.run(
        ["/usr/bin/curl", "-sS", "-m", "40", "-A", "DealRadar research", url],
        check=False, capture_output=True,
    )
    if completed.returncode != 0 or not completed.stdout:
        return []
    return parse_yield_xml(completed.stdout.decode("utf-8", errors="replace"))


def _csv(path, rows, fields):
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _money(value):
    if value is None:
        return "n/a"
    return "%.4f" % value


def _write_reports(deals, contracts, priced, stats, feed_years, feed_rows):
    lines = [
        "# Hypothetical put experiment",
        "",
        CLAIM,
        "",
        "The question is whether DealRadar's acquisition settings move the theoretical put price relative to Black-Scholes and a European Cox-Ross-Rubinstein tree that share the same spot, strike, time, rate, and realized volatility. It is not a test against option market prices. No bid or ask was created.",
        "",
        "## Cohort",
        "",
        "%d acquisitions have usable stored terms, a stock close on the first session after the announcement, and at least 20 closes before that session. Cash deals: %d. Stock deals: %d." % (stats["deals"], stats["cash_deals"], stats["stock_deals"]),
        "",
        "Each deal becomes nine hypothetical puts: strikes at 80, 90, and 100 percent of the valuation-date close, and expirations 30, 60, and 90 calendar days later. Contracts: %d." % stats["contracts"],
        "",
        "## Assumptions held in the base case",
        "",
        "- Close probability %s. Pending-stock probability %s. Neither is a filing estimate or a trained probability." % (BASE_P_CLOSE, BASE_P_PENDING),
        "- Days to the expected close: %d. This is not the later outcome date. The pending-scenario weight is one minus the existing resolve formula. The failure weight is one minus the close probability, times that same resolve. A separate failure probability is not an input." % BASE_DAYS_TO_CLOSE,
        "- Downside is the stored close from the session before the announcement. It is an experiment downside, not a break price quoted in the filing.",
        "- Volatility is the 20-return sample standard deviation of closes strictly before the valuation date, times the square root of 252.",
        "- The risk-free rate is the Treasury par yield for the matching maturity: 1 month for 30 days, 2 months for 60 days, and 3 months for 90 days. The yield has to be dated on the valuation date or at most five days earlier. The published percent is divided by 100. A missing maturity is not replaced.",
        "- The binomial column in the comparison is European, with 100 steps, so it can sit next to Black-Scholes. An American tree is also recorded. It is not a market quote.",
        "",
        "## What the base prices did",
        "",
        "Treasury yields were found for %d contracts and missing for %d. Black-Scholes was priced for %d. DealRadar was priced for %d. The other DealRadar rows are missing an input, most often the acquirer price on a stock deal." % (
            stats["rates_found"], stats["rates_missing"], stats["conventional_priced"], stats["deal_radar_priced"]),
        "",
        "Where both DealRadar and Black-Scholes priced (%d contracts), the median DealRadar minus Black-Scholes gap is %s. On %d of those contracts the absolute gap is larger than 20 percent of the Black-Scholes price. That threshold is a description of this sample. It is not a claim that either price is closer to a market." % (
            stats["comparable"], _money(stats["median_gap"]), stats["material_count"]),
        "",
        "Moving the close probability from 0.20 to 0.95, with every other input fixed, changes DealRadar by a median of %s across the cash contracts. Black-Scholes moves by a median of %s on that same sweep, which is the check that the conventional price does not depend on the acquisition probability." % (
            _money(stats["median_p_close_range"]), _money(stats["median_bs_range_when_p_close_moves"])),
        "",
        "Stock deals stay in the contract file. Their exchange ratios have no stored acquirer price, so DealRadar has no dollar consideration and those contracts are left out of the sensitivity.",
        "",
        "## Files",
        "",
        "- `reports/hypothetical_puts/contracts.csv`",
        "- `reports/hypothetical_puts/model_prices.csv`",
        "- `reports/hypothetical_puts/sensitivity.csv`",
        "- `reports/hypothetical_put_data_quality.md`",
        "",
        "Treasury feed years requested: %s. Parsed yield rows: %d." % (", ".join(str(year) for year in feed_years) or "none", feed_rows),
        "",
    ]
    with open(REPORT, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))

    quality = [
        "# Hypothetical put data quality",
        "",
        "No historical option contract or quote was added. Outcome dates were stored beside the contracts and were not used as model inputs.",
        "",
        "| Ticker | Announcement | Valuation | Terms | Spot | Stored consideration | Pre-announcement close |",
        "| --- | --- | --- | --- | ---: | --- | ---: |",
    ]
    for deal in deals:
        consideration = deal["offer_price"] if deal["consideration"] == "cash" else deal["exchange_ratio"]
        quality.append("| %s | %s | %s | %s | %.4f | %s | %s |" % (
            deal["target_ticker"], deal["announcement_date"], deal["valuation_date"], deal["consideration"],
            deal["spot"], consideration, "" if deal["price_before"] is None else "%.4f" % deal["price_before"],
        ))
    missing_rates = {}
    for contract in contracts:
        if contract["rate"] is None:
            missing_rates.setdefault(contract["rate_source"], 0)
            missing_rates[contract["rate_source"]] += 1
    quality.extend(["", "## Missing inputs", ""])
    if not missing_rates:
        quality.append("Every contract in this run had a matching Treasury yield within five days.")
    else:
        quality.append("| Reason | Contracts |")
        quality.append("| --- | ---: |")
        for reason, count in sorted(missing_rates.items()):
            quality.append("| %s | %d |" % (reason, count))
    quality.extend([
        "",
        "Acquirer prices stored for these deals: 0. Stock deals therefore have no DealRadar price.",
        "Bid and ask fields: empty on every row.",
        "The live card's 4.5 percent rate was not used.",
        "",
    ])
    flags = sorted({contract["notes"] for contract in contracts if contract["notes"]})
    quality.append("## Flags carried on the contracts")
    quality.append("")
    for flag in flags:
        quality.append("- %s" % flag)
    quality.append("")
    with open(QUALITY, "w", encoding="utf-8") as handle:
        handle.write("\n".join(quality))


def main():
    os.makedirs(OUT, exist_ok=True)
    deals_path = option_backtest.DEFAULT_DATABASE
    before = os.path.getmtime(deals_path)
    deals_conn = option_backtest.open_deals_readonly()
    if deals_conn is None:
        raise SystemExit("The filings database is not on this machine.")
    try:
        deals = select_deals(deals_conn)
    finally:
        deals_conn.close()
    years = sorted({int(deal["valuation_date"][:4]) for deal in deals})
    curve = []
    for year in years:
        curve.extend(_fetch(year))
    contracts = build_contracts(deals, curve)
    priced = price_contracts(contracts)
    sweeps = sensitivity(contracts)
    stats = summarize(deals, contracts, priced, sweeps)
    contract_fields = [
        "contract_id", "origin", "adsh", "target_name", "target_ticker", "announcement_date",
        "valuation_date", "outcome_not_used", "outcome_date_not_used", "kind", "underlying_price",
        "spot_source", "strike", "strike_rule", "expiration", "days", "volatility", "volatility_basis",
        "volatility_window", "rate", "rate_status", "rate_date", "rate_source", "consideration",
        "consideration_per_share", "exchange_ratio", "acquirer_price", "acquirer_price_source",
        "downside", "downside_source", "days_to_close", "days_to_close_source", "p_close",
        "p_close_source", "p_pending", "p_pending_source", "bid", "ask", "midpoint", "notes",
    ]
    price_fields = [
        "contract_id", "target_ticker", "consideration", "days", "strike_rule", "status",
        "deal_radar", "black_scholes", "binomial_european", "binomial_american",
        "deal_radar_minus_black_scholes", "deal_radar_minus_binomial", "black_scholes_minus_binomial",
        "weight_close", "weight_fail", "weight_pending", "weight_sum", "reasons", "claim",
    ]
    sweep_fields = [
        "contract_id", "target_ticker", "assumption", "assumption_value", "assumption_role",
        "weight_close", "weight_fail", "weight_pending", "weight_sum", "deal_radar",
        "black_scholes", "binomial_european", "deal_radar_minus_black_scholes",
    ]
    _csv(os.path.join(OUT, "contracts.csv"), contracts, contract_fields)
    _csv(os.path.join(OUT, "model_prices.csv"), priced, price_fields)
    _csv(os.path.join(OUT, "sensitivity.csv"), sweeps, sweep_fields)
    _write_reports(deals, contracts, priced, stats, years, len(curve))
    if os.path.getmtime(deals_path) != before:
        raise SystemExit("The filings database changed during the experiment.")
    print("deals", stats["deals"], "contracts", stats["contracts"], "rates", stats["rates_found"], "deal_radar", stats["deal_radar_priced"])
    print("wrote", OUT)


if __name__ == "__main__":
    main()
