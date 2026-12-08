"""Read historical option quotes from a provider into a separate database.

The filings database is only read. Nothing here invents a bid, an ask, or a
stock price. OptionMetrics is a WRDS product. Cboe DataShop historical files
are a paid download. ThetaData's free end-of-day feed is served by the Theta
Terminal on this machine. If that terminal is not running, no quote is stored.

A quote is kept only when the bid is positive, the ask is present and no lower
than the bid, the expiration is on or after the quote date, and the provider
timestamp falls on the requested session.
"""
import csv
import io
import json
import os
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

from historical.option_backtest import QUOTE_DATABASE
from historical.option_chain_store import init as init_quotes, insert_quote

THETA_URL = "http://127.0.0.1:25503/v3/option/history/eod"
VERIFIED = "role='target' AND IFNULL(is_amendment, 0)=0 AND duplicate_of IS NULL"


def connect_quotes(path=None):
    path = path or QUOTE_DATABASE
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    init_quotes(conn)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS ingested_option_quotes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL,
        contract_id TEXT NOT NULL,
        contract_id_source TEXT NOT NULL,
        ticker TEXT NOT NULL,
        kind TEXT NOT NULL,
        expiration TEXT NOT NULL,
        strike REAL NOT NULL,
        bid REAL,
        ask REAL,
        midpoint REAL,
        underlying_price REAL,
        underlying_source TEXT,
        quote_timestamp TEXT,
        source_timestamp TEXT,
        valuation_date TEXT NOT NULL,
        consideration TEXT,
        announcement_date TEXT,
        status TEXT NOT NULL,
        reasons TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS option_ingest_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        started_at TEXT NOT NULL,
        provider TEXT,
        pilot_size INTEGER NOT NULL,
        retrieved INTEGER NOT NULL,
        stored INTEGER NOT NULL
    );
    """)
    conn.commit()
    return conn


def _num(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _day(value):
    if value is None:
        return None
    text = str(value).strip()
    if len(text) >= 8 and text[:8].isdigit() and (len(text) == 8 or not text[8].isdigit()):
        try:
            return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
        except ValueError:
            return None
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def validate_contract(row):
    """Return the reasons a provider row cannot be stored. Empty means valid."""
    reasons = []
    kind = (row.get("kind") or "").lower()
    if kind not in ("call", "put"):
        reasons.append("The contract kind is missing.")
    strike = _num(row.get("strike"))
    if strike is None or strike <= 0:
        reasons.append("The strike is missing.")
    expiration = _day(row.get("expiration"))
    session = _day(row.get("valuation_date"))
    if expiration is None:
        reasons.append("The expiration is missing.")
    elif session is not None and expiration < session:
        reasons.append("The contract expired before the quote date.")
    if session is None:
        reasons.append("The requested valuation date is missing.")
    timestamp = row.get("quote_timestamp")
    stamp_day = _day(timestamp)
    if not timestamp or stamp_day is None:
        reasons.append("The provider quote timestamp is missing.")
    elif session is not None and stamp_day != session:
        reasons.append("The quote timestamp is not the requested session.")
    bid = _num(row.get("bid"))
    ask = _num(row.get("ask"))
    if bid is None:
        reasons.append("The bid is missing.")
    elif bid == 0:
        reasons.append("The bid is zero.")
    elif bid < 0:
        reasons.append("The bid is negative.")
    if ask is None:
        reasons.append("The ask is missing.")
    elif ask < 0:
        reasons.append("The ask is negative.")
    if bid is not None and ask is not None and ask < bid:
        reasons.append("The market is crossed.")
    if not row.get("contract_id"):
        reasons.append("The contract identifier is missing.")
    if not row.get("provider"):
        reasons.append("The provider name is missing.")
    return reasons


def contract_id(symbol, expiration, kind, strike):
    """An identifier built only from fields the provider returned."""
    day = _day(expiration)
    number = _num(strike)
    if not symbol or day is None or kind not in ("call", "put") or number is None:
        return None
    side = "C" if kind == "call" else "P"
    return "%s%s%s%08d" % (symbol, day.strftime("%y%m%d"), side, int(round(number * 1000)))


def _kind(value):
    text = str(value or "").strip().lower()
    if text in ("c", "call"):
        return "call"
    if text in ("p", "put"):
        return "put"
    return None


def _from_mapping(item, session, provider):
    kind = _kind(item.get("right") or item.get("kind") or item.get("put_call"))
    expiration = item.get("expiration") or item.get("exp")
    strike = item.get("strike")
    symbol = item.get("symbol") or item.get("root") or item.get("ticker")
    identifier = item.get("contract_id") or item.get("symbol_id") or item.get("osi")
    source = "provider" if identifier else "constructed from symbol, expiration, right, and strike"
    if not identifier:
        identifier = contract_id(symbol, expiration, kind, strike)
    return {
        "provider": provider,
        "contract_id": identifier,
        "contract_id_source": source,
        "ticker": symbol,
        "kind": kind,
        "expiration": None if _day(expiration) is None else _day(expiration).isoformat(),
        "strike": _num(strike),
        "bid": _num(item.get("bid")),
        "ask": _num(item.get("ask")),
        "quote_timestamp": item.get("created") or item.get("quote_timestamp") or item.get("timestamp"),
        "source_timestamp": item.get("last_trade") or item.get("last_trade_at"),
        "underlying_price": _num(item.get("underlying_price") or item.get("underlying") or item.get("stock_price")),
        "valuation_date": session.isoformat(),
    }


def parse_provider_body(raw, content_type, session, provider):
    """Turn a provider body into row dicts. An unrecognized body is an empty list."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    content_type = content_type or ""
    rows = []
    if "json" in content_type or text.lstrip().startswith(("{", "[")):
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return []
        items = payload
        if isinstance(payload, dict):
            items = payload.get("response") or payload.get("data") or []
        if isinstance(items, list) and items and isinstance(items[0], list):
            header = [str(name).strip().lower() for name in items[0]]
            items = [dict(zip(header, row)) for row in items[1:]]
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    rows.append(_from_mapping(item, session, provider))
        return rows
    reader = csv.DictReader(io.StringIO(text))
    for item in reader:
        lowered = {str(key).strip().lower(): value for key, value in item.items() if key}
        rows.append(_from_mapping(lowered, session, provider))
    return rows


def probe_theta():
    request = urllib.request.Request(THETA_URL, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return {"provider": "ThetaData", "available": response.status < 500,
                    "reason": "Theta Terminal answered on 127.0.0.1:25503."}
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 422):
            return {"provider": "ThetaData", "available": True,
                    "reason": "Theta Terminal is listening. A request without a symbol was refused, as expected."}
        return {"provider": "ThetaData", "available": False,
                "reason": "Theta Terminal returned HTTP %s. No quote was stored." % exc.code}
    except (urllib.error.URLError, TimeoutError, OSError):
        return {"provider": "ThetaData", "available": False,
                "reason": "Theta Terminal is not listening on 127.0.0.1:25503. The free end-of-day feed requires that terminal and a ThetaData account. No quote was requested and none was stored."}


def probe_optionmetrics():
    username = os.environ.get("WRDS_USERNAME")
    pgpass = os.path.expanduser("~/.pgpass")
    if not username and not os.path.exists(pgpass):
        return {"provider": "OptionMetrics", "available": False,
                "reason": "No WRDS username or ~/.pgpass is configured. OptionMetrics was not queried."}
    return {"provider": "OptionMetrics", "available": False,
            "reason": "A WRDS login file is present, but this pilot does not open a WRDS session. OptionMetrics was not queried."}


def probe_cboe(directory=None):
    directory = directory or os.path.join(os.path.dirname(QUOTE_DATABASE), "cboe")
    files = []
    if os.path.isdir(directory):
        files = [name for name in os.listdir(directory) if name.lower().endswith((".csv", ".zip"))]
    if not files:
        return {"provider": "Cboe DataShop", "available": False,
                "reason": "No Cboe DataShop file is on disk. The historical product is not a free API, so it was not queried."}
    return {"provider": "Cboe DataShop", "available": True,
            "reason": "Local Cboe files are present: %s." % ", ".join(sorted(files))}


def probe_providers():
    return [probe_theta(), probe_optionmetrics(), probe_cboe()]


def fetch_theta(symbol, session):
    """One end-of-day request. The caller decides whether the terminal is up."""
    day = session.strftime("%Y%m%d")
    query = urllib.parse.urlencode({
        "symbol": symbol,
        "expiration": "*",
        "start_date": day,
        "end_date": day,
        "right": "both",
        "format": "json",
        "strike_range": "8",
        "max_dte": "180",
    })
    request = urllib.request.Request(THETA_URL + "?" + query)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            body = response.read()
            content_type = response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"ok": False, "rows": [], "error": "ThetaData HTTP %s. %s" % (exc.code, detail)}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "rows": [], "error": "ThetaData did not answer. %s" % exc}
    return {"ok": True, "rows": parse_provider_body(body, content_type, session, "ThetaData"), "error": None}


def pilot_targets(deals_conn, limit=5):
    """The earliest verified cash or stock targets on or after 2023-06-01.

    That date is the first day ThetaData documents for its free end-of-day feed.
    At least one cash target and one stock target are kept when both exist.
    """
    rows = deals_conn.execute(
        """SELECT target_ticker, target_name, announcement_date, consideration, offer_price, exchange_ratio
           FROM historical_ma_transactions
           WHERE %s AND target_ticker IS NOT NULL AND target_ticker != ''
             AND announcement_date >= '2023-06-01'
             AND ((consideration='cash' AND offer_price > 0)
                  OR (consideration='stock' AND exchange_ratio > 0))
           ORDER BY announcement_date, target_ticker""" % VERIFIED
    ).fetchall()
    chosen = []
    seen = set()
    cash = stock = 0
    for row in rows:
        ticker = row["target_ticker"]
        if ticker in seen:
            continue
        kind = row["consideration"]
        if len(chosen) >= limit:
            break
        if len(chosen) == limit - 1 and cash == 0 and kind != "cash":
            continue
        if len(chosen) == limit - 1 and stock == 0 and kind != "stock":
            continue
        chosen.append(dict(row))
        seen.add(ticker)
        cash += kind == "cash"
        stock += kind == "stock"
    return chosen


def valuation_date(deals_conn, ticker, announcement):
    """The first stored stock session after the announcement, otherwise the next calendar day."""
    row = deals_conn.execute(
        """SELECT bar_date FROM historical_stock_prices
           WHERE ticker=? AND bar_date > ? AND close > 0
           ORDER BY bar_date LIMIT 1""",
        (ticker, announcement),
    ).fetchone()
    if row is not None:
        return row["bar_date"], "historical_stock_prices"
    day = date.fromisoformat(announcement) + timedelta(days=1)
    return day.isoformat(), "calendar day after the announcement; no stored stock session"


def _midpoint(bid, ask):
    if bid is None or ask is None or bid <= 0 or ask < bid:
        return None
    return (bid + ask) / 2.0


def _underlying(deals_conn, ticker, session, provider_price):
    if provider_price is not None and provider_price > 0:
        return provider_price, "provider"
    row = deals_conn.execute(
        """SELECT close FROM historical_stock_prices
           WHERE ticker=? AND bar_date=? AND close > 0
           ORDER BY source LIMIT 1""",
        (ticker, session.isoformat()),
    ).fetchone()
    if row is None:
        return None, None
    return row["close"], "historical_stock_prices"


def _store_row(quote_conn, row, status, reasons, consideration, announcement):
    midpoint = _midpoint(_num(row.get("bid")), _num(row.get("ask")))
    quote_conn.execute(
        """INSERT INTO ingested_option_quotes (
               provider, contract_id, contract_id_source, ticker, kind, expiration, strike,
               bid, ask, midpoint, underlying_price, underlying_source, quote_timestamp,
               source_timestamp, valuation_date, consideration, announcement_date, status, reasons
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            row.get("provider"), row.get("contract_id"), row.get("contract_id_source"), row.get("ticker"),
            row.get("kind"), row.get("expiration"), row.get("strike"), row.get("bid"), row.get("ask"),
            midpoint, row.get("underlying_price"), row.get("underlying_source"), row.get("quote_timestamp"),
            row.get("source_timestamp"), row.get("valuation_date"), consideration, announcement, status,
            json.dumps(reasons),
        ),
    )
    if status != "valid":
        return
    insert_quote(quote_conn, {
        "contract_symbol": row.get("contract_id"),
        "ticker": row.get("ticker"),
        "kind": row.get("kind"),
        "strike": row.get("strike"),
        "expiration": row.get("expiration"),
        "bid": row.get("bid"),
        "ask": row.get("ask"),
        "last_trade_at": row.get("source_timestamp"),
        "underlying_price": row.get("underlying_price"),
        "underlying_quote_at": row.get("valuation_date"),
        "collected_at": row.get("quote_timestamp"),
        "source": row.get("provider"),
    })


def run_pilot(deals_conn, quote_conn, fetch=None, probes=None, limit=5):
    """Request one post-announcement session for a few targets. Store only real rows."""
    targets = pilot_targets(deals_conn, limit)
    probes = probes if probes is not None else probe_providers()
    theta = next(item for item in probes if item["provider"] == "ThetaData")
    if fetch is not None:
        selected = "ThetaData"
    elif theta.get("available"):
        selected = "ThetaData"
        fetch = fetch_theta
    else:
        selected = None
    retrieved = 0
    excluded = {}
    matched = set()
    with_data = set()

    def add_reason(reason):
        excluded[reason] = excluded.get(reason, 0) + 1

    for target in targets:
        session_text, session_source = valuation_date(
            deals_conn, target["target_ticker"], target["announcement_date"])
        target["valuation_date"] = session_text
        target["valuation_date_source"] = session_source
        session = date.fromisoformat(session_text)
        if fetch is None:
            add_reason(theta["reason"])
            target["retrieved"] = 0
            target["error"] = theta["reason"]
            continue
        answer = fetch(target["target_ticker"], session)
        if not answer.get("ok"):
            add_reason(answer.get("error") or "The provider did not return a quote.")
            target["retrieved"] = 0
            target["error"] = answer.get("error")
            continue
        rows = [row for row in answer.get("rows") or [] if row.get("ticker") in (None, target["target_ticker"])]
        target["retrieved"] = len(rows)
        retrieved += len(rows)
        if rows:
            matched.add(target["target_ticker"])
        kept = 0
        for row in rows:
            row["ticker"] = row.get("ticker") or target["target_ticker"]
            price, source = _underlying(deals_conn, target["target_ticker"], session, row.get("underlying_price"))
            row["underlying_price"] = price
            row["underlying_source"] = source
            reasons = validate_contract(row)
            if session <= date.fromisoformat(target["announcement_date"]):
                reasons.append("The quote is not after the announcement.")
            status = "excluded" if reasons else "valid"
            for reason in reasons:
                add_reason(reason)
            _store_row(quote_conn, row, status, reasons, target["consideration"], target["announcement_date"])
            kept += status == "valid"
        target["valid"] = kept
        if kept:
            with_data.add(target["target_ticker"])
        target["error"] = None
    quote_conn.execute(
        """INSERT INTO option_ingest_runs (started_at, provider, pilot_size, retrieved, stored)
           VALUES (?, ?, ?, ?, ?)""",
        (datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), selected, len(targets), retrieved,
         quote_conn.execute("SELECT COUNT(*) FROM ingested_option_quotes WHERE status='valid'").fetchone()[0]),
    )
    quote_conn.commit()
    valid_rows = quote_conn.execute(
        "SELECT * FROM ingested_option_quotes WHERE status='valid'"
    ).fetchall()
    return {
        "providers": probes,
        "selected_provider": selected,
        "pilot_targets": targets,
        "targets_matched": len(matched),
        "tickers_with_option_data": len(with_data),
        "contracts_retrieved": retrieved,
        "valid_contracts": len(valid_rows),
        "valid_otm_puts": _count_otm_puts(valid_rows),
        "valid_cash": sum(1 for row in valid_rows if row["consideration"] == "cash"),
        "valid_stock": sum(1 for row in valid_rows if row["consideration"] == "stock"),
        "excluded": excluded,
    }


def _count_otm_puts(rows):
    count = 0
    for row in rows:
        if row["kind"] != "put":
            continue
        spot = row["underlying_price"]
        strike = row["strike"]
        if spot is not None and strike is not None and strike < spot:
            count += 1
    return count
