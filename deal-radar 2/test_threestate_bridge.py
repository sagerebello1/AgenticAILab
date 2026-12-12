"""The bridge to the trained three-state model returns deal-radar's scenario shape and sensible values."""
import pricing
import threestate_bridge as tb

DEAL = {"offer": 50.0, "downside": 38.0, "spot": 47.5, "cash": True}
CALL = {"kind": "call", "strike": 50.0, "days": 60, "rate": 0.04, "vol": 0.35, "premium": 0.60}
PUT = {"kind": "put", "strike": 45.0, "days": 60, "rate": 0.04, "vol": 0.35, "premium": 0.55}


def test_same_shape_as_pricing():
    old = pricing.scenario_value(DEAL, CALL, {"p_close": 0.85, "resolve": 0.5, "p_pending": 0.85})
    new = tb.scenario_value(DEAL, CALL)
    assert [s["key"] for s in new["scenarios"]] == [s["key"] for s in old["scenarios"]]
    for k in ("fair", "plain", "implied_close", "edge"):
        assert k in new


def test_weights_and_value():
    out = tb.scenario_value(DEAL, PUT)
    assert abs(sum(s["weight"] for s in out["scenarios"]) - 1.0) < 1e-12
    parts = sum(s["weight"] * s["value"] for s in out["scenarios"])
    assert out["fair"] > 0 and abs(parts - out["fair"]) < 0.05 * out["fair"] + 0.01
    assert 0.0 < out["p_close"] < 1.0
    assert abs(out["fallback"] - DEAL["downside"]) < 1e-9     # downside used as the fallback


def test_implied_close_moves_with_premium():
    cheap = tb.scenario_value(DEAL, dict(PUT, premium=0.30))
    dear = tb.scenario_value(DEAL, dict(PUT, premium=1.20))
    if cheap["implied_close"] is not None and dear["implied_close"] is not None:
        assert cheap["implied_close"] > dear["implied_close"]   # a dearer put implies more chance of a break


def test_calibrated_to_quotes():
    quotes = [(45.0, 60, "put", 0.45, 0.65), (42.5, 60, "put", 0.25, 0.40), (52.5, 60, "call", 0.15, 0.30),
              (45.0, 120, "put", 0.85, 1.10)]
    out = tb.scenario_value(DEAL, PUT, quotes=quotes)
    assert out["basis"].startswith("calibrated")
    assert 0.2 < out["fair"] < 1.2
