# Takeover options

A working version of the model in *Options on Takeover Targets: A Three-State Pricing Model Tested on Later Deals* (Charlie, December 2026), built for deals that are pending now.

When a company agrees to be bought, its stock stops behaving like an ordinary stock. By the time an option expires, the deal has closed and the stock is worth the offer, or it has broken and the stock falls back, or it is still pending. The model prices the target's options as a mix of those three states. The chance that the deal closes is never a free parameter: it is solved from the stock price, so the model always agrees with the stock market. Everything else is calibrated to the day's option quotes, each parameter pulled toward its typical value across 502 past deals.

This folder contains:

| | |
| --- | --- |
| **`web/`** | A single-page app. It shows a board of every pending deal with its chance of closing, its fallback price and its expected wait. Pick a deal to see the stock's three possible fates drawn as a price distribution, its volatility smile against the model, and every quote priced. You can also price any strike and expiry, or paste a chain and calibrate a deal of your own in the browser. |
| **`threestate/`** | A Python package that implements the model, its calibrator and the live-data pipeline using only the standard library: no numpy, no scipy, no API keys. |
| **`deals/pending.json`** | The pending US takeovers and their terms, researched from filings. |
| **`tests/`** | Checks of both engines, the Python package and the page's JavaScript, against the paper's own code on 40 public snapshots, plus checks of the model's identities. |

## Quick start

Python 3.8 or later. Nothing to install.

```bash
cd takeover-options
python3 -m threestate board
```

This prices every deal in `deals/pending.json` from the latest end-of-day data and writes `web/board.json`. The first run takes about 10 minutes, because the free data source answers slowly. Responses are cached in `~/.cache/threestate`, so later runs on the same day take about a minute.

```bash
python3 -m http.server -d web 8000
```

Then open http://localhost:8000.

Price one deal and print the fit:

```bash
python3 -m threestate deal SLAB --cash 231 --announced 2026-02-04
```

Use it as a library:

```python
from threestate import Deal, make_quote, calibrate, load_settings, price_option

st = load_settings()                                  # production: trained on 502 deals
deal = Deal(spot=47.50, r=0.04, cash=50.0,            # $50 cash offer, stock at $47.50
            s_pre=38.0, mkt_move=1.02, vol_ref=0.35)  # unaffected price, S&P move since, pre-deal vol
quotes = [make_quote(deal, 45, 0.25, False, 0.55, 0.75),
          make_quote(deal, 42.5, 0.25, False, 0.30, 0.45),
          make_quote(deal, 50, 0.25, True, 0.20, 0.35)]
fit = calibrate(st, deal, quotes)                     # search="paper": the fit the paper tested
print(fit.summary()["p_close"], fit.summary()["fallback"])
print(price_option(st, deal, fit.vals, K=40, T=0.5, call=False))
```

Run the tests (the JavaScript checks need Node.js, and are skipped without it):

```bash
python3 -m unittest discover -s tests -v
```

## What the model says, and how far to trust it

The research paper trained the model on 251 deals agreed from 2004 to mid-2011. It then priced, without any change, the options on the 251 deals agreed from mid-2011 to 2018, using OptionMetrics quotes from WRDS. In the table, each ratio is the model's average error on quotes it had not seen, divided by an alternative's, with a 95% interval. A ratio below 1 favours the model.

| Task | Alternative | Ratio |
| --- | --- | --- |
| Price a strike with no quote, inside the quoted range | tuned volatility smile | **0.70** (0.62–0.78) |
| | straight line between the neighbouring strikes | 0.88 (0.76–1.00) |
| Price a strike beyond the quoted range | tuned volatility smile | **0.67** (0.61–0.73) |
| | nearest strike's volatility held flat | **0.39** (0.34–0.44) |
| Price a contract quoted yesterday | yesterday's quote | 1.23 (1.08–1.40): yesterday's quote wins |
| Recent deals, 2022–2026, strike with no quote | tuned volatility smile | 1.23 (0.95–1.63): no advantage |

Use the model where a contract has no fresh quote of its own: strikes beyond the quoted range, unlisted expiries, and strikes near the offer or the fallback. Do not use it to second-guess a contract that was quoted yesterday. It was built for the jump when a deal breaks, but the paper could score it on only nine breaks, and it was more accurate on five of them.

## How the board is built

For each deal, on the latest date in the data:

1. **Inputs**, built by the rules of the paper's code (`src/dataset.py`). These are the target's close and its unaffected price: the last close at least five trading days before the announcement, as in the data the production settings were trained on, or before the first press report if that came earlier. They also include the S&P 500's move since then (SPY), the target's 30-day implied volatility before the deal, its expected dividend yield (zero once a payment is overdue), and the Treasury-bill curve.
2. **Quotes**, filtered as in the paper. A quote is kept if it expires in 5 days to 2.5 years, is out of the money, has both a bid and an ask, has a mid of at least 5 cents and a spread no wider than its mid, and stays inside the no-arbitrage and put-call parity bounds. Each error is counted in half-spreads.
3. **One calibration** with the production settings. It starts where the paper's code started: at the trained priors and at the previous snapshot's solution, keeping the better, with the local solver only. On 40 real chains this lands on the research code's own solution in 30 cases (`tests/test_model.py`). A wider search (more starting points and a simplex polish) runs alongside it. When the wider search fits the quotes better and reads the deal differently, the deal carries a warning with both readings. The paper set aside any snapshot with fewer than three usable quotes and priced it from the priors alone. The board fits every snapshot instead. With few quotes, the parameters stay at the priors unless the stock price contradicts them, and then move only as far as the stock price requires. Such deals are tagged *few quotes*.
4. **History**: the same fit every two weeks back to the announcement, oldest first. The day terms change is never used.
5. **Warnings** in plain words. They flag a fallback anchor that sits near today's price and a stock above the offer's present value. They also flag offers paid mostly in shares: the settings were trained on cash deals and the paper's test left out offers more than half in shares, so those readings are untested. Elections, collars, CVRs and competing bids are flagged too.
6. **Recently decided deals**: each deal in `recently_resolved` is priced on its last trading day before it closed or broke, next to the stock's first close afterwards.

Live merger targets often have thin option chains: most out-of-the-money quotes on a target near completion have no bid. Expect many deals to be tagged *few quotes*. That is the data, not a fault.

## Settings

`threestate/settings/` holds three sets of trained parameters. Each has a timing law, priors on the six parameters and the fixed constants, and none contains any deal-level data.

| Name | Trained on | Use |
| --- | --- | --- |
| `production` | all 502 deals, 2004–2018 (10,664 calibration days; timing from 694 deals) | live deals: the default |
| `as-tested-early` | the 251 deals agreed before 29 June 2011 | reproduces the paper's main test |
| `as-tested-late` | the 251 deals agreed from June 2011 to 2018 | reproduces the paper's reversed test |

## Adding or updating a deal

Edit `deals/pending.json`. Each deal is one record:

```json
{"ticker": "SLAB", "target": "Silicon Laboratories Inc.", "acquirer": "Texas Instruments",
 "announced": "2026-02-04", "unaffected_date": null, "leak": null,
 "cash": 231.0, "stock_ratio": null, "acquirer_ticker": "TXN",
 "revisions": [{"date": "2026-05-01", "new_cash": 240.0}],
 "election_or_collar": null, "cvr": null, "special_dividend": null,
 "expected_close": "first half of 2027", "key_approvals_remaining": "...",
 "go_shop_or_competing_bid": null, "sources": ["https://www.sec.gov/..."], "notes": "..."}
```

For a cash-and-stock deal, `cash` and `stock_ratio` hold the consideration per share, and `acquirer_ticker` is required. Under a prorated election, they hold the blended mix. Set `q_div` to override the dividend rule. Three optional fields handle terms the model cannot take as they stand:

- `collar`: a stock leg worth a fixed dollar amount while the acquirer trades inside a band, for example `{"stock_value": 27.0, "low": 67.5, "high": 112.5, "ratio_below": 0.40, "ratio_above": 0.24}`. Inside the band the leg is priced as cash. Outside it, the ratio is fixed at the band's edge.
- `skip_reason`: the deal stays listed but is not priced, and the page shows this reason. Use it for offers in a foreign currency, ratios set at closing, or acquirers listed only abroad.
- `model_note`: a caution shown with the deal.

Then rebuild the board.

## Nightly refresh

`ops/refresh.yml` is a GitHub Actions workflow that rebuilds the board every weekday evening and commits `web/board.json`. To turn it on, copy it into `.github/workflows/` at the repository root. It is left off so that nothing runs in this shared repository unless the team chooses it.

## Data and licences

- **Live data.** End-of-day option chains, stock prices, implied volatilities and dividends come from DoltHub's public `post-no-preference/options` and `post-no-preference/stocks` databases. Daily bill rates come from the US Treasury. No keys are needed.
- **Training data.** The settings were trained on OptionMetrics, CRSP and SDC data accessed through WRDS. Only fitted parameters are published here. No WRDS rows and no SDC deal identifiers are included.
- **Deal terms.** They come from company filings and releases, which are linked in each record.

This is research, not investment advice.
