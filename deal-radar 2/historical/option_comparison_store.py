"""Stored option-model comparisons. Rows are inserted, not replaced.

A later run with different assumptions gets its own rows. The inputs are
stored with the result so the same numbers can be priced again.
"""
import hashlib
import json
from datetime import datetime, timezone

import option_comparison


def init(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS option_comparison_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        started_at TEXT NOT NULL,
        model_version TEXT NOT NULL,
        quote_rows INTEGER NOT NULL,
        evaluated INTEGER NOT NULL,
        excluded INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS option_comparison_results (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id INTEGER NOT NULL,
        contract_symbol TEXT,
        ticker TEXT,
        kind TEXT,
        consideration TEXT,
        valuation_at TEXT,
        stock_price REAL,
        strike REAL,
        expiration TEXT,
        bid REAL,
        ask REAL,
        midpoint REAL,
        volatility REAL,
        volatility_source TEXT,
        rate REAL,
        status TEXT NOT NULL,
        reasons TEXT,
        deal_radar_value REAL,
        black_scholes_value REAL,
        deal_radar_absolute REAL,
        black_scholes_absolute REAL,
        deal_radar_percent REAL,
        black_scholes_percent REAL,
        smaller_absolute_error TEXT,
        bucket TEXT,
        input_hash TEXT,
        inputs_json TEXT,
        result_json TEXT,
        calculated_at TEXT NOT NULL,
        model_version TEXT NOT NULL
    );
    CREATE UNIQUE INDEX IF NOT EXISTS ux_option_comparison_inputs
        ON option_comparison_results(contract_symbol, valuation_at, model_version, input_hash);
    CREATE TABLE IF NOT EXISTS option_valuation_context (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ticker TEXT NOT NULL,
        known_on TEXT NOT NULL,
        downside REAL,
        downside_source TEXT,
        rate REAL,
        rate_source TEXT,
        days_to_close REAL,
        days_to_close_source TEXT,
        p_close REAL,
        p_close_source TEXT,
        p_pending REAL,
        p_pending_source TEXT,
        acquirer_price REAL,
        acquirer_price_source TEXT,
        source TEXT NOT NULL
    );
    """)
    conn.commit()


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hash(payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def start_run(conn, quote_rows, evaluated, excluded):
    cursor = conn.execute(
        """INSERT INTO option_comparison_runs
           (started_at, model_version, quote_rows, evaluated, excluded)
           VALUES (?, ?, ?, ?, ?)""",
        (_now(), option_comparison.MODEL_VERSION, quote_rows, evaluated, excluded),
    )
    conn.commit()
    return cursor.lastrowid


def insert_result(conn, run_id, row):
    """Insert one comparison. The same stored inputs are left as they were."""
    identity = {
        "contract_symbol": row.get("contract_symbol"),
        "valuation_at": row.get("valuation_at"),
        "inputs": row.get("inputs"),
    }
    digest = _hash(identity)
    existing = conn.execute(
        """SELECT id FROM option_comparison_results
           WHERE contract_symbol IS ? AND valuation_at IS ? AND model_version=? AND input_hash=?""",
        (row.get("contract_symbol"), row.get("valuation_at"), option_comparison.MODEL_VERSION, digest),
    ).fetchone()
    if existing is not None:
        return {"inserted": False, "id": existing["id"]}
    calculated = _now()
    cursor = conn.execute(
        """INSERT INTO option_comparison_results (
               run_id, contract_symbol, ticker, kind, consideration, valuation_at,
               stock_price, strike, expiration, bid, ask, midpoint, volatility, volatility_source,
               rate, status, reasons, deal_radar_value, black_scholes_value,
               deal_radar_absolute, black_scholes_absolute, deal_radar_percent, black_scholes_percent,
               smaller_absolute_error, bucket, input_hash, inputs_json, result_json,
               calculated_at, model_version
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            run_id, row.get("contract_symbol"), row.get("ticker"), row.get("kind"), row.get("consideration"),
            row.get("valuation_at"), row.get("stock_price"), row.get("strike"), row.get("expiration"),
            row.get("bid"), row.get("ask"), row.get("midpoint"), row.get("volatility"), row.get("volatility_source"),
            row.get("rate"), row.get("status"), json.dumps(row.get("reasons") or []),
            row.get("deal_radar_value"), row.get("black_scholes_value"),
            row.get("deal_radar_absolute"), row.get("black_scholes_absolute"),
            row.get("deal_radar_percent"), row.get("black_scholes_percent"),
            row.get("smaller_absolute_error"), row.get("bucket"), digest,
            json.dumps(row.get("inputs"), sort_keys=True, default=str),
            json.dumps(row.get("result"), sort_keys=True, default=str),
            calculated, option_comparison.MODEL_VERSION,
        ),
    )
    conn.commit()
    return {"inserted": True, "id": cursor.lastrowid}


def rows_for_run(conn, run_id):
    stored = conn.execute(
        """SELECT * FROM option_comparison_results WHERE run_id=? ORDER BY id""",
        (run_id,),
    ).fetchall()
    out = []
    for row in stored:
        item = dict(row)
        item["reasons"] = json.loads(item["reasons"] or "[]")
        out.append(item)
    return out


def latest_run(conn):
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "option_comparison_runs" not in names:
        return None
    return conn.execute(
        "SELECT * FROM option_comparison_runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
