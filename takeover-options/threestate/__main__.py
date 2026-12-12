"""Command line.

    python3 -m threestate board  [--deals deals/pending.json] [--out board/board.json] [--only SLAB,MKTX]
    python3 -m threestate deal   SLAB --cash 231 --announced 2026-02-04          # one live deal, printed
    python3 -m threestate settings
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="threestate", description="Three-state pricing model for options on takeover targets")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("board", help="price every deal in a deals file from the latest free data")
    b.add_argument("--deals", default=os.path.join(HERE, "deals", "pending.json"))
    b.add_argument("--out", default=os.path.join(HERE, "web", "board.json"))
    b.add_argument("--settings", default="production")
    b.add_argument("--only", default=None, help="comma-separated tickers")
    b.add_argument("--no-history", action="store_true")
    b.add_argument("--workers", type=int, default=10)
    d = sub.add_parser("deal", help="price one live deal and print the fit")
    d.add_argument("ticker")
    d.add_argument("--cash", type=float, required=True)
    d.add_argument("--announced", required=True, help="YYYY-MM-DD")
    d.add_argument("--unaffected-date", default=None)
    d.add_argument("--ratio", type=float, default=0.0)
    d.add_argument("--acquirer-ticker", default=None)
    d.add_argument("--date", default=None, help="default: latest date in the data")
    d.add_argument("--settings", default="production")
    sub.add_parser("settings", help="list the shipped settings")
    a = ap.parse_args(argv)
    if a.cmd == "board":
        from .board import build
        build(a.deals, a.out, a.settings, workers=a.workers, with_history=not a.no_history,
              only=set(a.only.split(",")) if a.only else None)
    elif a.cmd == "deal":
        from . import data as D
        from .board import price_deal
        from .settings import load
        import datetime as dt
        rec = dict(ticker=a.ticker.upper(), announced=a.announced, unaffected_date=a.unaffected_date, cash=a.cash,
                   stock_ratio=a.ratio or None, acquirer_ticker=a.acquirer_ticker)
        date = dt.date.fromisoformat(a.date or D.latest_date())
        curve = D.BillCurve(range(dt.date.fromisoformat(a.announced).year - 1, date.year + 1))
        res = price_deal(rec, date, curve, load(a.settings))
        f = res["fit"]
        print("%s on %s: spot %.2f, offer %.2f, %d clean quotes of %d" % (res["ticker"], res["inputs"]["date"], res["inputs"]["spot"],
              res["inputs"]["offer"], res["chain"]["clean"], res["chain"]["raw"]))
        print("closing probability %.1f%% | fallback %.2f | expected wait %.0f days | break vol %.0f%% | fit error %s half-spreads"
              % (100 * f["p_close"], f["fallback"], 365 * f["expected_wait_years"], 100 * f["break_vol"],
                 "%.2f" % f["mean_abs_error_half_spreads"] if f["mean_abs_error_half_spreads"] is not None else "-"))
        print("%-11s %8s %4s %8s %8s %8s %7s" % ("expiry", "strike", "type", "bid", "ask", "model", "error"))
        for q in res["quotes"]:
            print("%-11s %8.2f %4s %8.2f %8.2f %8.3f %7.2f" % (q["exp"], q["K"], "C" if q["call"] else "P", q["bid"], q["ask"],
                                                            q["model"], q["err"]))
    elif a.cmd == "settings":
        from .settings import available, load
        for n in available():
            s = load(n)
            print("%-16s %s" % (n, s.raw.get("description", "")))


if __name__ == "__main__":
    sys.exit(main())
