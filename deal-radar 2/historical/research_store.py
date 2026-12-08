"""Research contracts and experiment rows. This file is not the filings database.

Rows are inserted. A second insert of the same contract id is skipped, and
the first row is left as it was.
"""
import json
import os
import sqlite3
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
RESEARCH_DATABASE = os.path.join(os.path.dirname(HERE), "data", "historical", "option_research.sqlite")


def connect(path=None):
    path = path or RESEARCH_DATABASE
    directory = os.path.dirname(path)
    if directory and path != ":memory:":
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    init(conn)
    return conn


def init(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS research_contracts (
            id INTEGER PRIMARY KEY,
            contract_id TEXT NOT NULL UNIQUE,
            target_name TEXT,
            target_ticker TEXT,
            announcement_date TEXT,
            closing_date TEXT,
            outcome TEXT,
            consideration TEXT,
            consideration_per_share REAL,
            exchange_ratio REAL,
            underlying_price REAL,
            kind TEXT,
            strike REAL,
            expiration TEXT,
            valuation_date TEXT,
            volatility REAL,
            volatility_basis TEXT,
            volatility_window INTEGER,
            rate REAL,
            rate_source TEXT,
            bid REAL,
            ask REAL,
            midpoint REAL,
            quote_timestamp TEXT,
            data_source TEXT,
            origin TEXT NOT NULL,
            downside REAL,
            days_to_close REAL,
            p_close REAL,
            p_pending REAL,
            acquirer_price REAL,
            status_notes TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS research_runs (
            id INTEGER PRIMARY KEY,
            experiment TEXT NOT NULL,
            started_at TEXT NOT NULL,
            contract_count INTEGER,
            evaluated INTEGER,
            excluded INTEGER,
            notes TEXT
        );
        CREATE TABLE IF NOT EXISTS research_results (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL,
            contract_id TEXT,
            status TEXT NOT NULL,
            payload TEXT NOT NULL,
            FOREIGN KEY (run_id) REFERENCES research_runs(id)
        );
    """)
    conn.commit()


def insert_contract(conn, row):
    """Store one actual or hypothetical contract. Returns False when the id already exists."""
    origin = row.get("origin")
    if origin not in ("actual", "hypothetical"):
        raise ValueError("A contract must be marked actual or hypothetical.")
    if not row.get("contract_id"):
        raise ValueError("A contract needs an id.")
    if origin == "hypothetical" and any(row.get(name) is not None for name in ("bid", "ask", "midpoint")):
        raise ValueError("A hypothetical contract cannot carry a bid, an ask, or a midpoint.")
    if origin == "actual" and not row.get("data_source"):
        raise ValueError("An actual contract needs the provider that supplied it.")
    now = datetime.utcnow().isoformat() + "Z"
    cursor = conn.execute(
        """INSERT INTO research_contracts (
            contract_id, target_name, target_ticker, announcement_date, closing_date, outcome,
            consideration, consideration_per_share, exchange_ratio, underlying_price, kind, strike,
            expiration, valuation_date, volatility, volatility_basis, volatility_window, rate,
            rate_source, bid, ask, midpoint, quote_timestamp, data_source, origin, downside,
            days_to_close, p_close, p_pending, acquirer_price, status_notes, created_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(contract_id) DO NOTHING""",
        (
            row.get("contract_id"), row.get("target_name"), row.get("target_ticker"),
            row.get("announcement_date"), row.get("closing_date"), row.get("outcome"),
            row.get("consideration"), row.get("consideration_per_share"), row.get("exchange_ratio"),
            row.get("underlying_price"), row.get("kind"), row.get("strike"), row.get("expiration"),
            row.get("valuation_date"), row.get("volatility"), row.get("volatility_basis"),
            row.get("volatility_window"), row.get("rate"), row.get("rate_source"), row.get("bid"),
            row.get("ask"), row.get("midpoint"), row.get("quote_timestamp"), row.get("data_source"),
            origin, row.get("downside"), row.get("days_to_close"), row.get("p_close"),
            row.get("p_pending"), row.get("acquirer_price"), row.get("status_notes"), now,
        ),
    )
    conn.commit()
    return cursor.rowcount == 1


def contracts(conn):
    return conn.execute("SELECT * FROM research_contracts ORDER BY valuation_date, contract_id").fetchall()


def start_run(conn, experiment, count, evaluated, excluded, notes):
    cursor = conn.execute(
        """INSERT INTO research_runs (experiment, started_at, contract_count, evaluated, excluded, notes)
           VALUES (?,?,?,?,?,?)""",
        (experiment, datetime.utcnow().isoformat() + "Z", count, evaluated, excluded, notes),
    )
    conn.commit()
    return cursor.lastrowid


def insert_result(conn, run_id, contract_id, status, payload):
    conn.execute(
        "INSERT INTO research_results (run_id, contract_id, status, payload) VALUES (?,?,?,?)",
        (run_id, contract_id, status, json.dumps(payload)),
    )
    conn.commit()


def latest_results(conn, experiment):
    run = conn.execute(
        "SELECT * FROM research_runs WHERE experiment=? ORDER BY id DESC LIMIT 1",
        (experiment,),
    ).fetchone()
    if run is None:
        return None, []
    rows = conn.execute(
        "SELECT contract_id, status, payload FROM research_results WHERE run_id=? ORDER BY id",
        (run["id"],),
    ).fetchall()
    parsed = []
    for row in rows:
        payload = json.loads(row["payload"])
        payload["contract_id"] = row["contract_id"]
        payload["status"] = row["status"]
        parsed.append(payload)
    return dict(run), parsed
