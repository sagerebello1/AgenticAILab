"""threestate: the three-state pricing model for options on takeover targets.

    from threestate import Deal, make_quote, calibrate, load_settings
    st = load_settings()                                   # trained on 502 deals, 2004-2018
    deal = Deal(spot=45.0, r=0.042, cash=50.0, s_pre=33.0, mkt_move=1.02, vol_ref=0.40)
    quotes = [make_quote(deal, K=40, T=0.25, call=False, bid=0.55, ask=0.75), ...]
    fit = calibrate(st, deal, quotes)
    fit.summary()            # closing probability, fallback, expected wait, fit error
    price_option(st, deal, fit.vals, K=47.5, T=0.5, call=True)
"""
from .model import Deal, Quote, Settings, make_quote, price_option, price_quotes, state, distribution, delta, implied_vol
from .calibrate import calibrate, Fit
from .settings import load as load_settings, available as available_settings

__all__ = ["Deal", "Quote", "Settings", "make_quote", "price_option", "price_quotes", "state", "distribution", "delta",
           "implied_vol", "calibrate", "Fit", "load_settings", "available_settings"]
__version__ = "1.0.0"
