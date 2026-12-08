# Market-price validation

Twenty GILD put quotes from 2026-02-24 were priced with DealRadar, Black-Scholes, and a 100-step European binomial tree, then compared with the bid/ask midpoint. The measured errors do not support a claim that DealRadar is more accurate. The sample is one cash deal on one day, so it is not a general ranking.

## Result

| Model | Contracts | MAE | RMSE | Bias (model − midpoint) |
| --- | ---: | ---: | ---: | ---: |
| DealRadar | 20 | $9.56 | $9.87 | +$9.56 |
| Black-Scholes | 20 | $0.30 | $0.37 | +$0.16 |
| Binomial, European, 100 steps | 20 | $0.30 | $0.37 | +$0.16 |

Exact means: DealRadar MAE 9.5649, RMSE 9.8720, bias +9.5649. Black-Scholes MAE 0.2977, RMSE 0.3729, bias +0.1553. Binomial MAE 0.2975, RMSE 0.3747, bias +0.1580.

DealRadar’s price is above the midpoint on all 20 contracts. Black-Scholes and the tree stay within about a dollar of the midpoint on each contract and within a few cents of each other.

Cash acquisitions: the table above. Stock acquisitions: no quote was retrieved, so there is no stock error.

## Why the DealRadar prices are high on this name

The stored cash offer is $115. The stored close on the quote date is $147.64. The pre-specified downside is the close before the announcement, $151.40. With a close probability of 0.70, a pending-stock probability of 0.60, and 180 days to the expected close, a put that expires in 17 to 52 days is almost entirely the pending scenario. That scenario marks the stock at `0.60 × 115 + 0.40 × 151.40`, about $129.56. A put struck at 135 to 146 is then well in the money. The 146 strike expiring 2026-03-13 is an example: midpoint $2.60, DealRadar $16.37, Black-Scholes $3.15, binomial $3.15.

Black-Scholes and the tree use the $147.64 close, so the same strikes are slightly out of the money.

These settings were fixed in the earlier hypothetical-put experiment, before any of these quotes were scored. They were not adjusted to shrink the midpoint error. Adjusting them on these 20 contracts would no longer be an out-of-sample test.

## Shared inputs

Every scored contract used the same valuation date, the stored GILD close of $147.64, realized volatility of 0.3189 from the 20 daily log returns before 2026-02-24, and the Treasury par yield on that date. Lives of 1 to 45 days used the 1-month yield, 3.72%. Lives of 46 to 75 days used the 2-month yield, 3.73%. The DoltHub `vol` column was not read. Implied volatility was not used. The expiration payoff was not used as the premium.

DealRadar also received the cash offer, the pre-announcement close as downside, and the three frozen settings above. No acquirer price was invented.

## Contracts

Quotes: public DoltHub SQL API, repository `post-no-preference/options`, table `option_chain`, ref `master`. The pull was puts with strikes from 110 to 147, limited to 20 rows. It is not the full chain. All 20 have a positive bid and an ask above the bid. The median bid/ask spread is $1.61 and the median midpoint is $2.55, so the midpoint is a wide-market reference.

Per-contract prices and signed errors are in `reports/market_validation/scored_quotes.csv`. The raw rows are in `reports/market_validation/gild_2026-02-24_puts.json`.

## What this sample cannot say

Twenty contracts on one underlying and one session are not independent, and the count is below 30. A lower MAE on a later, broader set of quotes would be a different result. This run says only that, on these 20 GILD puts, DealRadar is farther from the stored midpoint than Black-Scholes or the binomial tree.
