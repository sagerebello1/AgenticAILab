"""Score stored option quotes with the two existing models.

A quote is excluded when the bid, ask, same-day stock price, deal terms, or
another required input is missing. Nothing here invents a quote, a downside,
a close date, a rate, or a volatility. Implied volatility stored on the quote
is recorded and is not passed to either model, because that number was solved
from the same bid and ask.

Realized volatility, when there are enough earlier closes, is the sample
standard deviation of close-to-close log returns over the last 20 sessions
before the valuation date, annualized with sqrt(252). The valuation day's
close is not part of that window.

Deal terms come from a target filing dated on or before the quote. Outcome
dates and later prices are not read. Assumptions come only from
option_valuation_context rows whose known_on date is on or before the quote.
"""
import math
import os
from datetime import date

import option_comparison
from historical.option_comparison_store import init, insert_result, latest_run, rows_for_run, start_run

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATABASE = os.path.join(os.path.dirname(HERE), "data", "historical", "ma.sqlite")
QUOTE_DATABASE = os.path.join(os.path.dirname(HERE), "data", "historical", "option_quotes.sqlite")
VERIFIED = "role='target' AND IFNULL(is_amendment, 0)=0 AND duplicate_of IS NULL"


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
    if value is None:
        return None
    text = str(value).strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _tables(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def realized_volatility(closes):
    """Annualized close-to-close volatility from the last 20 sessions. None if shorter."""
    window = [price for price in closes if price is not None and price > 0][-21:]
    if len(window) < 21:
        return None
    returns = []
    for previous, current in zip(window, window[1:]):
        if previous <= 0 or current <= 0:
            return None
        returns.append(math.log(current / previous))
    if len(returns) != 20:
        return None
    mean = sum(returns) / 20.0
    variance = sum((item - mean) ** 2 for item in returns) / 19.0
    return math.sqrt(variance) * math.sqrt(252.0)


def _deal(conn, ticker, valuation):
    if "historical_ma_transactions" not in _tables(conn):
        return None
    rows = conn.execute(
        """SELECT announcement_date, consideration, offer_price, exchange_ratio, target_ticker
           FROM historical_ma_transactions
           WHERE target_ticker=? AND %s
           ORDER BY announcement_date DESC, adsh DESC""" % VERIFIED,
        (ticker,),
    ).fetchall()
    for row in rows:
        announced = _day(row["announcement_date"])
        if announced is None or announced > valuation:
            continue
        consideration = row["consideration"]
        if consideration == "cash" and _num(row["offer_price"]) is not None and _num(row["offer_price"]) > 0:
            return row
        if consideration == "stock" and _num(row["exchange_ratio"]) is not None and _num(row["exchange_ratio"]) > 0:
            return row
        if consideration == "mixed" and _num(row["offer_price"]) is not None and _num(row["exchange_ratio"]) is not None:
            return row
    return None


def _context(conn, ticker, valuation):
    if "option_valuation_context" not in _tables(conn):
        return None
    rows = conn.execute(
        """SELECT * FROM option_valuation_context
           WHERE ticker=? ORDER BY known_on DESC, id DESC""",
        (ticker,),
    ).fetchall()
    for row in rows:
        known = _day(row["known_on"])
        if known is not None and known <= valuation:
            return row
    return None


def _closes_before(conn, ticker, valuation):
    if "historical_stock_prices" not in _tables(conn):
        return []
    rows = conn.execute(
        """SELECT bar_date, close FROM historical_stock_prices
           WHERE ticker=? AND close IS NOT NULL AND close > 0
           ORDER BY bar_date""",
        (ticker,),
    ).fetchall()
    closes = []
    seen = set()
    for row in rows:
        day = _day(row["bar_date"])
        if day is None or day >= valuation or day in seen:
            continue
        seen.add(day)
        closes.append(row["close"])
    return closes


def _close_on(conn, ticker, valuation):
    if "historical_stock_prices" not in _tables(conn):
        return None
    rows = conn.execute(
        """SELECT close FROM historical_stock_prices
           WHERE ticker=? AND bar_date=? AND close IS NOT NULL AND close > 0
           ORDER BY source""",
        (ticker, valuation.isoformat()),
    ).fetchall()
    if not rows:
        return None
    return rows[0]["close"]


def assess_quote(conn, quote, market_conn=None):
    """Decide whether one stored quote can be priced. Does not write.

    market_conn, when set, is the read-only deal and stock database.
    Quotes and comparison rows stay on conn.
    """
    market = market_conn or conn
    reasons = []
    valuation = _day(quote["collected_at"] if "collected_at" in quote.keys() else quote.get("collected_at"))
    expiration = _day(quote["expiration"] if "expiration" in quote.keys() else quote.get("expiration"))
    ticker = quote["ticker"] if "ticker" in quote.keys() else quote.get("ticker")
    kind = quote["kind"] if "kind" in quote.keys() else quote.get("kind")
    bid = _num(quote["bid"] if "bid" in quote.keys() else quote.get("bid"))
    ask = _num(quote["ask"] if "ask" in quote.keys() else quote.get("ask"))
    strike = _num(quote["strike"] if "strike" in quote.keys() else quote.get("strike"))
    if valuation is None:
        reasons.append("The quote has no valuation date.")
    if kind not in ("call", "put"):
        reasons.append("The contract kind is missing.")
    if strike is None or strike <= 0:
        reasons.append("The strike is missing.")
    if expiration is None:
        reasons.append("The expiration is missing.")
    elif valuation is not None and expiration < valuation:
        reasons.append("The quote is after the option expired.")
    if bid is None or ask is None:
        reasons.append("The historical bid or ask is missing.")
    elif bid < 0 or ask < 0 or ask < bid:
        reasons.append("The historical bid and ask are not a usable quote.")
    implied = _num(quote["implied_volatility"] if "implied_volatility" in quote.keys() else quote.get("implied_volatility"))
    if implied is not None:
        reasons.append("The quote's implied volatility was not used, because it is solved from the same bid and ask.")
    if reasons and valuation is None:
        return _excluded(quote, reasons, None, None, None, None)

    spot = None if valuation is None else _close_on(market, ticker, valuation)
    underlying = _num(quote["underlying_price"] if "underlying_price" in quote.keys() else quote.get("underlying_price"))
    underlying_day = _day(quote["underlying_quote_at"] if "underlying_quote_at" in quote.keys() else quote.get("underlying_quote_at"))
    if spot is None and underlying is not None and underlying_day == valuation:
        spot = underlying
        spot_source = "option-quote-underlying"
    elif spot is not None:
        spot_source = "historical_stock_prices"
        if underlying is not None and underlying_day == valuation and abs(underlying - spot) > max(0.01, 0.005 * spot):
            reasons.append("The quote's underlying price and the stored stock close disagree.")
            spot = None
    else:
        spot_source = None
        reasons.append("No stock close is stored on the valuation date.")

    deal = None if valuation is None else _deal(market, ticker, valuation)
    if deal is None and valuation is not None:
        reasons.append("No verified target terms were stored on or before the valuation date.")
    context = None if valuation is None else _context(market, ticker, valuation)
    if context is None and valuation is not None:
        reasons.append("No downside, close horizon, rate, or scenario probability was stored on or before the valuation date.")

    vol = None
    vol_source = None
    if valuation is not None and ticker:
        vol = realized_volatility(_closes_before(market, ticker, valuation))
        if vol is None:
            reasons.append("Fewer than 20 closes are stored before the valuation date, so realized volatility was not calculated.")
        else:
            vol_source = "realized-close-to-close-20"

    days = None
    if valuation is not None and expiration is not None and expiration >= valuation:
        days = (expiration - valuation).days

    assumptions = {
        "kind": kind,
        "spot": spot,
        "strike": strike,
        "days": days,
        "bid": bid,
        "ask": ask,
        "volatility": vol,
        "sources": {
            "spot": spot_source or "not recorded",
            "strike": "option-quote",
            "days": "expiration minus valuation date",
            "bid": "option-quote",
            "ask": "option-quote",
            "volatility": vol_source or "not recorded",
        },
        "volatility_independent": vol_source == "realized-close-to-close-20",
    }
    if deal is not None:
        assumptions["consideration"] = deal["consideration"]
        assumptions["acquisition_price"] = deal["offer_price"]
        assumptions["cash_amount"] = deal["offer_price"]
        assumptions["exchange_ratio"] = deal["exchange_ratio"]
        assumptions["sources"]["acquisition_price"] = "historical_ma_transactions"
        assumptions["sources"]["cash_amount"] = "historical_ma_transactions"
        assumptions["sources"]["exchange_ratio"] = "historical_ma_transactions"
    if context is not None:
        assumptions.update({
            "downside": context["downside"],
            "rate": context["rate"],
            "days_to_close": context["days_to_close"],
            "p_close": context["p_close"],
            "p_pending": context["p_pending"],
            "acquirer_price": context["acquirer_price"],
        })
        assumptions["sources"].update({
            "downside": context["downside_source"] or "option_valuation_context",
            "rate": context["rate_source"] or "option_valuation_context",
            "days_to_close": context["days_to_close_source"] or "option_valuation_context",
            "p_close": context["p_close_source"] or "option_valuation_context",
            "p_pending": context["p_pending_source"] or "option_valuation_context",
            "acquirer_price": context["acquirer_price_source"] or "option_valuation_context",
        })

    blocking = [reason for reason in reasons if not reason.startswith("The quote's implied volatility")]
    if blocking:
        return _excluded(quote, reasons, assumptions, spot, vol, vol_source)
    result = option_comparison.compare(assumptions)
    if result["deal_radar"]["value"] is None or result["black_scholes"]["value"] is None or result["market"]["midpoint"] is None:
        reasons.append("A model input was still missing after the stored rows were read.")
        reasons.extend(result["missing"])
        return _excluded(quote, reasons, assumptions, spot, vol, vol_source)
    return {
        "status": "evaluated",
        "reasons": [reason for reason in reasons if reason.startswith("The quote's implied volatility")],
        "contract_symbol": quote["contract_symbol"] if "contract_symbol" in quote.keys() else quote.get("contract_symbol"),
        "ticker": ticker,
        "kind": kind,
        "consideration": assumptions.get("consideration"),
        "valuation_at": valuation.isoformat(),
        "stock_price": spot,
        "strike": strike,
        "expiration": expiration.isoformat(),
        "bid": bid,
        "ask": ask,
        "midpoint": result["market"]["midpoint"],
        "volatility": vol,
        "volatility_source": vol_source,
        "rate": assumptions.get("rate"),
        "deal_radar_value": result["deal_radar"]["value"],
        "black_scholes_value": result["black_scholes"]["value"],
        "deal_radar_absolute": result["errors"]["deal_radar_absolute"],
        "black_scholes_absolute": result["errors"]["black_scholes_absolute"],
        "deal_radar_percent": result["errors"]["deal_radar_percent"],
        "black_scholes_percent": result["errors"]["black_scholes_percent"],
        "smaller_absolute_error": result["errors"]["smaller_absolute_error"],
        "bucket": result["bucket"],
        "inputs": assumptions,
        "result": result,
    }


def _excluded(quote, reasons, assumptions, spot, vol, vol_source):
    def field(name):
        if assumptions and assumptions.get(name) is not None:
            return assumptions.get(name)
        if name in ("bid", "ask", "strike", "kind"):
            return quote[name] if name in quote.keys() else quote.get(name)
        return None
    valuation = _day(quote["collected_at"] if "collected_at" in quote.keys() else quote.get("collected_at"))
    expiration = _day(quote["expiration"] if "expiration" in quote.keys() else quote.get("expiration"))
    return {
        "status": "excluded",
        "reasons": reasons,
        "contract_symbol": quote["contract_symbol"] if "contract_symbol" in quote.keys() else quote.get("contract_symbol"),
        "ticker": quote["ticker"] if "ticker" in quote.keys() else quote.get("ticker"),
        "kind": field("kind"),
        "consideration": None if not assumptions else assumptions.get("consideration"),
        "valuation_at": None if valuation is None else valuation.isoformat(),
        "stock_price": spot,
        "strike": field("strike"),
        "expiration": None if expiration is None else expiration.isoformat(),
        "bid": field("bid"),
        "ask": field("ask"),
        "midpoint": None,
        "volatility": vol,
        "volatility_source": vol_source,
        "rate": None if not assumptions else assumptions.get("rate"),
        "deal_radar_value": None,
        "black_scholes_value": None,
        "deal_radar_absolute": None,
        "black_scholes_absolute": None,
        "deal_radar_percent": None,
        "black_scholes_percent": None,
        "smaller_absolute_error": None,
        "bucket": None,
        "inputs": assumptions,
        "result": None,
    }


def assess_database(conn):
    """Read quotes and score what can be scored. Does not write comparison rows."""
    tables = _tables(conn)
    if "option_chain_quotes" not in tables:
        summary = option_comparison.aggregate([])
        summary["quotes"] = 0
        summary["reason"] = "No option quote table is in this database. No historical comparison was scored."
        return summary, []
    quotes = conn.execute("SELECT * FROM option_chain_quotes ORDER BY collected_at, contract_symbol").fetchall()
    scored = [assess_quote(conn, quote) for quote in quotes]
    summary = option_comparison.aggregate(scored)
    summary["quotes"] = len(quotes)
    if not quotes:
        summary["reason"] = "The option quote table has no rows. No historical comparison was scored."
    return summary, scored


def run(conn):
    """Score the stored quotes and insert the rows for this run."""
    summary, scored = assess_database(conn)
    if "option_chain_quotes" not in _tables(conn):
        summary["stored"] = False
        return summary
    init(conn)
    run_id = start_run(conn, summary["quotes"], summary["evaluated"], summary["excluded"])
    stored = 0
    for row in scored:
        inserted = insert_result(conn, run_id, row)
        stored += 1 if inserted["inserted"] else 0
    summary["run_id"] = run_id
    summary["stored_rows"] = stored
    summary["stored"] = True
    summary["model_version"] = option_comparison.MODEL_VERSION
    return summary


def stored_report(conn, run_id=None):
    """Metrics from rows already stored. Does not price anything new."""
    if "option_comparison_runs" not in _tables(conn):
        summary = option_comparison.aggregate([])
        summary["reason"] = "No comparison run has been stored."
        return summary, []
    if run_id is None:
        latest = latest_run(conn)
        if latest is None:
            summary = option_comparison.aggregate([])
            summary["reason"] = "No comparison run has been stored."
            return summary, []
        run_id = latest["id"]
    rows = rows_for_run(conn, run_id)
    summary = option_comparison.aggregate(rows)
    summary["run_id"] = run_id
    summary["model_version"] = option_comparison.MODEL_VERSION
    return summary, rows


def _connect(path, readonly):
    import sqlite3
    if readonly:
        conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def open_default():
    if not os.path.exists(DEFAULT_DATABASE):
        return None
    return _connect(DEFAULT_DATABASE, readonly=False)


def open_deals_readonly():
    """The filings database. Callers must not write to this connection."""
    if not os.path.exists(DEFAULT_DATABASE):
        return None
    return _connect(DEFAULT_DATABASE, readonly=True)


def open_quotes():
    """Option quotes and comparison rows. This file is not the filings database."""
    if not os.path.exists(QUOTE_DATABASE):
        return None
    return _connect(QUOTE_DATABASE, readonly=False)


def assess_separated(deals_conn, quote_conn):
    """Score quotes from quote_conn with terms from deals_conn. Does not write."""
    if "option_chain_quotes" not in _tables(quote_conn):
        summary = option_comparison.aggregate([])
        summary["quotes"] = 0
        summary["reason"] = "No option quote table is in the quote database. No historical comparison was scored."
        return summary, []
    quotes = quote_conn.execute(
        "SELECT * FROM option_chain_quotes ORDER BY collected_at, contract_symbol"
    ).fetchall()
    scored = [assess_quote(quote_conn, quote, deals_conn) for quote in quotes]
    summary = option_comparison.aggregate(scored)
    summary["quotes"] = len(quotes)
    if not quotes:
        summary["reason"] = "The option quote table has no rows. No historical comparison was scored."
    return summary, scored


def run_separated(deals_conn, quote_conn):
    """Score quotes using deal terms from deals_conn. Writes only to quote_conn."""
    summary, scored = assess_separated(deals_conn, quote_conn)
    if not scored:
        summary["stored"] = False
        return summary
    init(quote_conn)
    run_id = start_run(quote_conn, summary["quotes"], summary["evaluated"], summary["excluded"])
    stored = 0
    for row in scored:
        inserted = insert_result(quote_conn, run_id, row)
        stored += 1 if inserted["inserted"] else 0
    summary["run_id"] = run_id
    summary["stored_rows"] = stored
    summary["stored"] = True
    summary["model_version"] = option_comparison.MODEL_VERSION
    return summary
