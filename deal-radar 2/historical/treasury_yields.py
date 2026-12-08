"""US Treasury par yields from the public daily yield-curve feed.

A yield is used only when that maturity was published on, or within five
days before, the valuation date. A missing maturity stays missing. Nothing
here copies a nearby maturity or today's rate into the gap.
"""
import xml.etree.ElementTree as ET
from datetime import date, datetime

FEED = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value=%s"
HORIZON_MONTHS = {30: 1, 60: 2, 90: 3}
MAX_GAP_DAYS = 5


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_yield_xml(text):
    """Rows of date and decimal yields. The feed publishes percents, so 5.48 becomes 0.0548."""
    if not text or "NEW_DATE" not in text:
        return []
    root = ET.fromstring(text)
    rows = []
    for node in root.iter():
        if _local(node.tag) != "properties":
            continue
        values = {}
        for child in list(node):
            values[_local(child.tag)] = (child.text or "").strip()
        raw_day = values.get("NEW_DATE") or ""
        if len(raw_day) < 10:
            continue
        try:
            day = datetime.strptime(raw_day[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        months = {}
        for month, field in ((1, "BC_1MONTH"), (2, "BC_2MONTH"), (3, "BC_3MONTH")):
            raw = values.get(field)
            if raw in (None, ""):
                months[month] = None
                continue
            try:
                percent = float(raw)
            except ValueError:
                months[month] = None
                continue
            months[month] = None if percent != percent else percent / 100.0
        rows.append({"date": day, "months": months})
    rows.sort(key=lambda row: row["date"])
    return rows


def rate_for(rows, valuation, horizon):
    """The matching par yield on or before the valuation date, or a missing flag."""
    valuation = valuation if isinstance(valuation, date) else date.fromisoformat(str(valuation)[:10])
    month = HORIZON_MONTHS.get(horizon)
    if month is None:
        return {"rate": None, "status": "missing", "rate_date": None,
                "source": "No Treasury maturity is mapped to this horizon."}
    chosen = None
    for row in rows:
        if row["date"] > valuation:
            break
        if row["months"].get(month) is not None:
            chosen = row
    label = "%d-month Treasury par yield" % month
    if chosen is None:
        return {"rate": None, "status": "missing", "rate_date": None,
                "source": "No %s was published on or before the valuation date." % label}
    gap = (valuation - chosen["date"]).days
    if gap > MAX_GAP_DAYS:
        return {"rate": None, "status": "missing", "rate_date": chosen["date"].isoformat(),
                "source": "The latest %s is %d days before the valuation date, so it was not used." % (label, gap)}
    return {
        "rate": chosen["months"][month],
        "status": "treasury",
        "rate_date": chosen["date"].isoformat(),
        "source": "US Treasury daily par yield curve, %s, %s, published percent divided by 100." % (label, chosen["date"].isoformat()),
    }
