"""Market-price errors. The fixture quote is not written as history."""
from datetime import date, timedelta

from historical.market_validation import evaluate_quote, metrics
from historical.treasury_yields import parse_yield_xml

XML = """<feed xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices" xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata">
<entry><content><m:properties>
<d:NEW_DATE m:type="Edm.DateTime">2024-02-13T00:00:00</d:NEW_DATE>
<d:BC_1MONTH m:type="Edm.Double">5.00</d:BC_1MONTH>
<d:BC_2MONTH m:type="Edm.Double">5.10</d:BC_2MONTH>
<d:BC_3MONTH m:type="Edm.Double">5.20</d:BC_3MONTH>
</m:properties></content></entry></feed>"""


def _deal():
    return {
        "target_ticker": "CASH", "announcement_date": "2024-01-15", "consideration": "cash",
        "offer_price": 60, "exchange_ratio": None, "price_before": 48,
    }


def _bars():
    start = date(2024, 1, 1)
    bars = [(start + timedelta(days=offset), 50.0) for offset in range(50)]
    return bars


def _quote(**over):
    row = {
        "contract_id": "real-1", "data_source": "fixture", "valuation_date": "2024-02-13",
        "expiration": "2024-04-13", "kind": "put", "strike": 45, "bid": 1.0, "ask": 1.4,
    }
    row.update(over)
    return row


def test_a_real_quote_is_scored_against_the_midpoint_and_assumptions_stay_fixed():
    row = evaluate_quote(_quote(), _deal(), _bars(), parse_yield_xml(XML))
    assert row["status"] == "evaluated"
    assert row["midpoint"] == 1.2
    assert "midpoint" in row["claim"]
    assert "not an expiration payoff" in row["claim"]
    assert row["errors"]["black_scholes"]["signed"] == row["black_scholes"] - 1.2
    assert row["assumptions_fixed_before_scoring"] is True
    summary = metrics([row, {
        "status": "evaluated", "consideration": "cash", "kind": "put",
        "errors": {
            "deal_radar": {"signed": 1.0, "absolute": 1.0, "squared": 1.0},
            "black_scholes": {"signed": -1.0, "absolute": 1.0, "squared": 1.0},
            "binomial": {"signed": 0.0, "absolute": 0.0, "squared": 0.0},
        },
    }])
    assert summary["evaluated"] == 2
    assert abs(summary["black_scholes"]["mae"] - (abs(row["errors"]["black_scholes"]["signed"]) + 1) / 2) < 1e-9
    assert "inconclusive" in summary["conclusion"]


def test_bad_quotes_and_hypotheticals_are_excluded_and_an_empty_sample_names_no_winner():
    crossed = evaluate_quote(_quote(bid=2, ask=1), _deal(), _bars(), parse_yield_xml(XML))
    assert crossed["status"] == "excluded"
    assert any("crossed" in reason for reason in crossed["reasons"])
    zero = evaluate_quote(_quote(bid=0, ask=1), _deal(), _bars(), parse_yield_xml(XML))
    assert any("zero" in reason for reason in zero["reasons"])
    hypo = evaluate_quote(_quote(origin="hypothetical"), _deal(), _bars(), parse_yield_xml(XML))
    assert hypo["status"] == "excluded"
    empty = metrics([])
    assert empty["evaluated"] == 0
    assert empty["deal_radar"]["mae"] is None
    assert "No model is more accurate" in empty["conclusion"]


if __name__ == "__main__":
    test_a_real_quote_is_scored_against_the_midpoint_and_assumptions_stay_fixed()
    test_bad_quotes_and_hypotheticals_are_excluded_and_an_empty_sample_names_no_winner()
    print("ok")
