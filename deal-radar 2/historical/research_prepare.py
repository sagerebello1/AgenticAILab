"""What the filings database can support, and the checks a contract must pass.

The filings database is read only. Nothing here writes a quote, a rate, a
downside, or a probability. A close on or after the valuation date is not
used in realized volatility.
"""
import math
import os
from datetime import date

from historical.option_backtest import VERIFIED

TREASURY_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "historical", "treasury_par_yields.csv")


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _day(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def realized_volatility(closes_before, window=20):
    """Sample volatility from the last `window` log returns. The caller must already drop the valuation day and every later close."""
    window = int(window)
    if window < 2:
        return None
    closes = list(closes_before or [])
    if len(closes) < window + 1:
        return None
    tail = closes[-(window + 1):]
    returns = []
    for earlier, later in zip(tail, tail[1:]):
        if earlier <= 0 or later <= 0:
            return None
        returns.append(math.log(later / earlier))
    if len(returns) != window:
        return None
    mean = sum(returns) / float(window)
    variance = sum((item - mean) ** 2 for item in returns) / float(window - 1)
    return math.sqrt(variance) * math.sqrt(252.0)


def volatility_as_of(bars, valuation, window=20):
    """bars are {'date': date, 'close': float}, oldest first. Only dates before valuation are used."""
    valuation = _day(valuation) if not isinstance(valuation, date) else valuation
    if valuation is None:
        return None
    prior = [bar["close"] for bar in bars if bar["date"] < valuation]
    return realized_volatility(prior, window)


def validate_quote(bid, ask, quote_day, session):
    """Reasons a historical bid/ask cannot be a market midpoint. An empty list means the quote is usable."""
    reasons = []
    bid = _num(bid)
    ask = _num(ask)
    if bid is None:
        reasons.append("The bid is missing.")
    elif bid < 0:
        reasons.append("The bid is negative.")
    elif bid == 0:
        reasons.append("The bid is zero.")
    if ask is None:
        reasons.append("The ask is missing.")
    elif ask < 0:
        reasons.append("The ask is negative.")
    if bid is not None and ask is not None and ask < bid:
        reasons.append("The market is crossed.")
    if session is not None and quote_day != session:
        reasons.append("The quote timestamp is not the valuation session.")
    return reasons


def _usable(row):
    kind = row["consideration"]
    if kind == "cash" and _num(row["offer_price"]) is not None and _num(row["offer_price"]) > 0:
        return True
    if kind == "stock" and _num(row["exchange_ratio"]) is not None and _num(row["exchange_ratio"]) > 0:
        return True
    if kind == "mixed" and _num(row["offer_price"]) is not None and _num(row["exchange_ratio"]) is not None and _num(row["offer_price"]) > 0 and _num(row["exchange_ratio"]) > 0:
        return True
    return False


def _bars(conn):
    grouped = {}
    rows = conn.execute(
        """SELECT ticker, bar_date, close FROM historical_stock_prices
           WHERE close IS NOT NULL AND close > 0 ORDER BY ticker, bar_date"""
    )
    for row in rows:
        day = _day(row["bar_date"])
        if day is None:
            continue
        series = grouped.setdefault(row["ticker"], [])
        if series and series[-1]["date"] == day:
            continue
        series.append({"date": day, "close": row["close"]})
    return grouped


def inventory(conn):
    """Count what a backtest could use. Does not create contracts."""
    deals = conn.execute(
        """SELECT t.adsh, t.target_name, t.target_ticker, t.announcement_date, t.consideration,
                  t.offer_price, t.exchange_ratio, o.outcome, o.outcome_date, o.price_before
           FROM historical_ma_transactions t
           LEFT JOIN historical_deal_outcomes o ON o.adsh = t.adsh
           WHERE %s""" % VERIFIED.replace("role=", "t.role=").replace("is_amendment", "t.is_amendment").replace("duplicate_of", "t.duplicate_of")
    ).fetchall()
    bars = _bars(conn)
    counts = {
        "verified_targets": len(deals),
        "with_ticker": 0,
        "cash_terms": 0,
        "stock_terms": 0,
        "mixed_terms": 0,
        "outcome_closed": 0,
        "outcome_terminated": 0,
        "outcome_unresolved": 0,
        "outcome_date_stored": 0,
        "price_before_stored_not_used_as_downside": 0,
        "valuation_session_after_announcement": 0,
        "twenty_closes_before_that_session": 0,
        "skeleton_for_a_hypothetical_contract": 0,
        "actual_listed_contracts_in_this_database": 0,
        "risk_free_rate_rows": 0,
        "treasury_file_present": os.path.exists(TREASURY_FILE),
    }
    tickers = set()
    for row in deals:
        if row["target_ticker"]:
            counts["with_ticker"] += 1
            tickers.add(row["target_ticker"])
        if row["consideration"] == "cash" and _num(row["offer_price"]) and _num(row["offer_price"]) > 0:
            counts["cash_terms"] += 1
        elif row["consideration"] == "stock" and _num(row["exchange_ratio"]) and _num(row["exchange_ratio"]) > 0:
            counts["stock_terms"] += 1
        elif row["consideration"] == "mixed" and _usable(row):
            counts["mixed_terms"] += 1
        outcome = row["outcome"] or "unresolved"
        if outcome == "closed":
            counts["outcome_closed"] += 1
        elif outcome in ("terminated", "failed"):
            counts["outcome_terminated"] += 1
        else:
            counts["outcome_unresolved"] += 1
        if row["outcome_date"]:
            counts["outcome_date_stored"] += 1
        if _num(row["price_before"]) and _num(row["price_before"]) > 0:
            counts["price_before_stored_not_used_as_downside"] += 1
        announced = _day(row["announcement_date"])
        series = bars.get(row["target_ticker"]) or []
        later = [bar for bar in series if announced is not None and bar["date"] > announced]
        if not later:
            continue
        counts["valuation_session_after_announcement"] += 1
        valuation = later[0]["date"]
        prior = [bar for bar in series if bar["date"] < valuation]
        if len(prior) >= 21:
            counts["twenty_closes_before_that_session"] += 1
            if _usable(row):
                counts["skeleton_for_a_hypothetical_contract"] += 1
    counts["distinct_tickers"] = len(tickers)
    counts["stock_price_source"] = "yahoo-chart rows already stored in historical_stock_prices"
    counts["missing_for_a_scored_contract"] = [
        "No listed option contract, strike, or expiration is stored.",
        "No historical option bid or ask is stored.",
        "No risk-free rate is stored. The 4.5% figure on the live card is not copied in.",
        "No downside, days to the expected close, close probability, or pending probability is stored as a dated assumption.",
        "price_before is a stored stock close. It is not used as the downside.",
        "outcome_date is the later outcome date. It is not used as the expected close on the valuation date.",
    ]
    return counts
