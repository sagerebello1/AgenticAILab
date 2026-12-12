"""Free public data for live deals: DoltHub end-of-day option chains, stock prices, implied volatilities
and dividends (post-no-preference/options and post-no-preference/stocks), and the US Treasury's daily
bill rates. Standard library only; every response is cached on disk for the day.

These are the sources the paper's recent sample used, and the WRDS sample's inputs were built by the same
rules (src/dataset.py), so the trained settings apply to inputs built here.
"""
import bisect
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import time
import urllib.parse
import urllib.request

DOLT = "https://www.dolthub.com/api/v1alpha1/post-no-preference/{repo}/master"
TREASURY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
            "{year}/all?type=daily_treasury_bill_rates&field_tdr_date_value={year}&page&_format=csv")
UA = "takeover-options (research tool)"
CACHE = os.environ.get("THREESTATE_CACHE", os.path.join(os.path.expanduser("~"), ".cache", "threestate"))
MARKET = "SPY"


class DataError(Exception):
    pass


def _get(url, timeout=120, retries=5):
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:                      # network, HTTP 5xx
            last = exc
            time.sleep(min(2 ** attempt, 20))
    raise DataError("%s: %s" % (url[:120], last))


def _cached(key, fetch, max_age_hours=12):
    path = os.path.join(CACHE, hashlib.sha1(key.encode()).hexdigest()[:20] + ".json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age_hours * 3600:
        with open(path) as fh:
            return json.load(fh)
    val = fetch()
    os.makedirs(CACHE, exist_ok=True)
    tmp = path + ".tmp%d" % os.getpid()
    with open(tmp, "w") as fh:
        json.dump(val, fh)
    os.replace(tmp, path)
    return val


def dolt(repo, sql, max_age_hours=12):
    """Rows of one SQL query on a DoltHub repository (at most 1,000 rows per query)."""
    def fetch():
        for attempt in range(4):
            payload = json.loads(_get(DOLT.format(repo=repo) + "?" + urllib.parse.urlencode({"q": sql})))
            status = payload.get("query_execution_status")
            if status == "RowLimit":
                raise DataError("DoltHub truncated the result at 1,000 rows: " + sql[:100])
            if status == "Success":
                return payload.get("rows") or []
            msg = payload.get("query_execution_message") or ""
            if "deadline" not in msg and "timeout" not in msg.lower():
                break
            time.sleep(3 * (attempt + 1))             # DoltHub's query timeout is transient under load
        raise DataError("DoltHub: %s" % msg)
    return _cached(repo + "\n" + sql, fetch, max_age_hours)


def _sym(s):
    if not s.replace(".", "").replace("-", "").isalnum():
        raise ValueError("bad symbol %r" % s)
    return s.upper()


def _days(start, end):
    a, b = dt.date.fromisoformat(str(start)), dt.date.fromisoformat(str(end))
    return [(a + dt.timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def _in(values):
    return "('" + "','".join(values) + "')"


def latest_date(today=None):
    """The latest date with an option chain in the data. Both tables are keyed by date first, so the query
    names the dates it looks at (a scan of the whole table times out)."""
    today = today or dt.date.today()
    days = _days(today - dt.timedelta(days=20), today)
    rows = dolt("options", "SELECT DISTINCT date FROM volatility_history WHERE date IN %s AND act_symbol='%s'"
                % (_in(days), MARKET), max_age_hours=1)
    if not rows:
        raise DataError("no data in the 20 days to %s" % today)
    last = max(r["date"] for r in rows)
    probe = dolt("options", "SELECT expiration FROM option_chain WHERE date='%s' AND act_symbol='%s' LIMIT 1"
                 % (last, MARKET), max_age_hours=1)
    return last if probe else sorted(r["date"] for r in rows)[-2]


def chain(symbol, date):
    """Every quote of the symbol's chain on a date: (expiration, strike, call, bid, ask)."""
    s = _sym(symbol)
    base = "SELECT expiration, strike, call_put, bid, ask FROM option_chain WHERE date='%s' AND act_symbol='%s'" % (date, s)
    try:
        rows = dolt("options", base + " ORDER BY expiration, strike, call_put")
    except DataError as exc:                         # a chain over 1,000 rows: one query per expiry
        if "1,000" not in str(exc):
            raise
        exps = [r["expiration"] for r in dolt("options", "SELECT DISTINCT expiration FROM option_chain WHERE date='%s' "
                                                         "AND act_symbol='%s' ORDER BY expiration" % (date, s))]
        rows = []
        for e in exps:
            rows += dolt("options", base + " AND expiration='%s' ORDER BY strike, call_put" % e)
    return [(r["expiration"], float(r["strike"]), r["call_put"].lower().startswith("c"),
             float(r["bid"] or 0), float(r["ask"] or 0)) for r in rows]


_MEM = {}          # (table, symbol) -> {date: row}, filled by prefetch(); closes() and vols() read it first
_COVER = {}        # (table, symbol) -> set of calendar dates prefetch() has asked for
_TABLES = {"ohlcv": ("stocks", "close"), "volatility_history": ("options", "iv_current, hv_current")}


def prefetch(table, symbols, start, end, workers=10, max_rows=900):
    """Fetch many symbols over a date range with few requests. DoltHub answers each request in 10-20 seconds
    whatever its size, so the cost is the number of requests: this asks for symbols x dates in blocks of up to
    max_rows rows, in parallel, and keeps the answers in memory for closes() and vols()."""
    from concurrent.futures import ThreadPoolExecutor
    repo, cols = _TABLES[table]
    syms = set()
    for x in symbols:
        try:
            syms.add(_sym(x))
        except ValueError:                 # an unusual ticker is looked up on its own later (and reported)
            pass
    syms = sorted(syms)
    days = _days(start, end)
    step = max(7, int(max_rows / max(len(syms), 1) * 7 / 5))      # calendar days per block (5 trading days a week)
    sym_blocks = [syms[i:i + max(1, max_rows // 5)] for i in range(0, len(syms), max(1, max_rows // 5))]
    jobs = [(sb, days[i:i + step]) for sb in sym_blocks for i in range(0, len(days), step)]

    def one(job):
        sb, ds = job
        return sb, ds, dolt(repo, "SELECT date, act_symbol, %s FROM %s WHERE date IN %s AND act_symbol IN %s"
                            % (cols, table, _in(ds), _in(sb)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for sb, ds, rows in ex.map(one, jobs):
            for r in rows:
                _MEM.setdefault((table, r["act_symbol"]), {})[r["date"]] = r
            for x in sb:
                _COVER.setdefault((table, x), set()).update(ds)
    return len(jobs)


def _rows(table, symbol, start, end):
    s = _sym(symbol)
    days = _days(start, end)
    cov = _COVER.get((table, s), ())
    if all(d in cov for d in days):
        mem = _MEM.get((table, s), {})
        return [mem[d] for d in days if d in mem]
    repo, cols = _TABLES[table]
    out = []
    for i in range(0, len(days), 90):
        out += dolt(repo, "SELECT date, %s FROM %s WHERE date IN %s AND act_symbol='%s'" % (cols, table, _in(days[i:i + 90]), s))
    return out


def closes(symbol, start, end):
    """[(date, close)] of the symbol between two dates. ohlcv is keyed by (date, symbol), so the query lists
    the calendar dates it wants: a lookup by key, where a range condition scans every symbol."""
    return sorted((dt.date.fromisoformat(r["date"]), float(r["close"])) for r in _rows("ohlcv", symbol, start, end)
                  if r["close"] is not None)


def vols(symbol, start, end):
    """[(date, implied vol, historical vol)]: DoltHub's 30-day figures, by key lookup as in closes()."""
    f = lambda v: float(v) if v not in (None, "") and float(v) > 0 else None
    return sorted((dt.date.fromisoformat(r["date"]), f(r["iv_current"]), f(r["hv_current"]))
                  for r in _rows("volatility_history", symbol, start, end))


def dividends(symbol):
    s = _sym(symbol)
    rows = dolt("stocks", "SELECT ex_date, amount FROM dividend WHERE act_symbol='%s' ORDER BY ex_date" % s,
                max_age_hours=72)
    return [(r["ex_date"], float(r["amount"])) for r in rows if r["amount"]]


def close_on_or_before(series, date, max_back=4):
    ds = [d for d, _ in series]
    i = bisect.bisect_right(ds, date) - 1
    if i < 0 or (date - ds[i]).days > max_back:
        return None, None
    return series[i]


def vol_on_or_before(series, date, max_back=10):
    """(implied, historical): each the latest non-missing value within max_back days on or before date."""
    out = [None, None]
    for d, iv, hv in reversed([r for r in series if r[0] <= date]):
        if (date - d).days > max_back:
            break
        if out[0] is None and iv:
            out[0] = iv
        if out[1] is None and hv:
            out[1] = hv
        if out[0] and out[1]:
            break
    return tuple(out)


def realized_vol(series, date, window_days=90, min_obs=4):
    pts = [(d, c) for d, c in series if date - dt.timedelta(days=window_days) <= d <= date]
    if len(pts) < min_obs + 1:
        return None
    rets = [math.log(b[1] / a[1]) for a, b in zip(pts[:-1], pts[1:])]
    yrs = [max((b[0] - a[0]).days * 252.0 / 365.0, 1.0) / 252.0 for a, b in zip(pts[:-1], pts[1:])]
    return math.sqrt(sum(r * r for r in rets) / sum(yrs))


def expected_yield(divs, date, spot, grace_days=30):
    """The research code's dividend rule (src/dataset.py expected_yield): the latest regular dividend
    times its frequency, and zero once a payment is overdue (targets often stop paying while pending)."""
    if not spot:
        return 0.0
    rows = sorted((dt.date.fromisoformat(d), a) for d, a in divs if a and dt.date.fromisoformat(d) <= date)
    recent = [(d, a) for d, a in rows if d > date - dt.timedelta(days=730)]
    if len(recent) < 2:
        return 0.0
    amts = sorted(a for _, a in recent)
    n = len(amts)
    med = amts[n // 2] if n % 2 else 0.5 * (amts[n // 2 - 1] + amts[n // 2])
    regular = [(d, a) for d, a in recent if a <= 1.5 * med]
    ds = [d for d, _ in regular]
    gaps = sorted((b - a).days for a, b in zip(ds[:-1], ds[1:]) if (b - a).days >= 20)
    if gaps:
        m = len(gaps)
        g = gaps[m // 2] if m % 2 else 0.5 * (gaps[m // 2 - 1] + gaps[m // 2])
    else:
        g = 91.0
    gap = min(max(float(g), 25.0), 370.0)
    if (date - ds[-1]).days > gap + grace_days:
        return 0.0
    return min(regular[-1][1] * 365.0 / gap / spot, 0.15)


class BillCurve:
    """Continuously compounded Treasury-bill rates at 13, 26 and 52 weeks, from the Treasury's daily file
    (bank-discount yields converted as in the research code)."""
    TENORS = ((91, "13 WEEKS BANK DISCOUNT"), (182, "26 WEEKS BANK DISCOUNT"), (364, "52 WEEKS BANK DISCOUNT"))

    def __init__(self, years):
        self.rows = {}
        for y in sorted(set(years)):
            text = _cached("treasury-bills-%d" % y, lambda y=y: _get(TREASURY.format(year=y)).decode("utf-8", "replace"),
                           max_age_hours=6)
            for row in csv.DictReader(io.StringIO(text)):
                d = dt.datetime.strptime(row["Date"], "%m/%d/%Y").date()
                vals = []
                for days, col in self.TENORS:
                    v = row.get(col)
                    if v in (None, "", "N/A"):
                        vals = None
                        break
                    price = 1 - float(v) / 100 * days / 360
                    vals.append(-math.log(price) / (days / 365))
                if vals:
                    self.rows[d] = vals
        self.dates = sorted(self.rows)
        if not self.dates:
            raise DataError("no Treasury bill rates")

    def at(self, date):
        i = bisect.bisect_right(self.dates, date) - 1
        if i < 0:
            raise DataError("no bill rates on or before %s" % date)
        return self.rows[self.dates[i]]

    def rate(self, date, T):
        row = self.at(date)
        ts = [d / 365 for d, _ in self.TENORS]
        if T <= ts[0]:
            return row[0]
        if T >= ts[-1]:
            return row[-1]
        for (t0, r0), (t1, r1) in zip(zip(ts, row), zip(ts[1:], row[1:])):
            if t0 <= T <= t1:
                return r0 + (r1 - r0) * (T - t0) / (t1 - t0)
