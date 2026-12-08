# Hypothetical put experiment

Theoretical comparison of hypothetical puts. This is not a historical market-price backtest.

The question is whether DealRadar's acquisition settings move the theoretical put price relative to Black-Scholes and a European Cox-Ross-Rubinstein tree that share the same spot, strike, time, rate, and realized volatility. It is not a test against option market prices. No bid or ask was created.

## Cohort

15 acquisitions have usable stored terms, a stock close on the first session after the announcement, and at least 20 closes before that session. Cash deals: 7. Stock deals: 8.

Each deal becomes nine hypothetical puts: strikes at 80, 90, and 100 percent of the valuation-date close, and expirations 30, 60, and 90 calendar days later. Contracts: 135.

## Assumptions held in the base case

- Close probability 0.7. Pending-stock probability 0.6. Neither is a filing estimate or a trained probability.
- Days to the expected close: 180. This is not the later outcome date. The pending-scenario weight is one minus the existing resolve formula. The failure weight is one minus the close probability, times that same resolve. A separate failure probability is not an input.
- Downside is the stored close from the session before the announcement. It is an experiment downside, not a break price quoted in the filing.
- Volatility is the 20-return sample standard deviation of closes strictly before the valuation date, times the square root of 252.
- The risk-free rate is the Treasury par yield for the matching maturity: 1 month for 30 days, 2 months for 60 days, and 3 months for 90 days. The yield has to be dated on the valuation date or at most five days earlier. The published percent is divided by 100. A missing maturity is not replaced.
- The binomial column in the comparison is European, with 100 steps, so it can sit next to Black-Scholes. An American tree is also recorded. It is not a market quote.

## What the base prices did

Treasury yields were found for 123 contracts and missing for 12. Black-Scholes was priced for 123. DealRadar was priced for 57. The other DealRadar rows are missing an input, most often the acquirer price on a stock deal.

Where both DealRadar and Black-Scholes priced (57 contracts), the median DealRadar minus Black-Scholes gap is 2.9752. On 55 of those contracts the absolute gap is larger than 20 percent of the Black-Scholes price. The sign depends on the stored cash figure. On the 42 contracts where that figure is below the valuation close, the median gap is 9.3053: the close scenario is a lower stock, so the put is worth more than a put priced from the market spot. On the 15 contracts where the cash figure is above the spot, the median gap is -0.4313. That split is a description of these stored figures. It is not a claim that either price is closer to a market.

The base case sets the expected close 180 days out. A 30-day or 60-day put then has a pending weight of 0.97, and a 90-day put has a pending weight of about 0.89. The close probability only moves the thin resolved slice. Across the cash contracts, the median DealRadar range is 0.3870 when the close probability moves from 0.20 to 0.95, 9.3110 when the pending-stock probability moves from 0.20 to 0.95, 8.4105 when the downside is scaled from 70 to 115 percent of the pre-announcement close, 3.1393 when the cash figure is scaled from 90 to 110 percent, and 1.2627 when the assumed days to close move from 60 to 360. Black-Scholes and the European tree do not move on any of those sweeps. Their median range is 0.

Stock deals stay in the contract file. Their exchange ratios have no stored acquirer price, so DealRadar has no dollar consideration and those contracts are left out of the sensitivity.

## Files

- `reports/hypothetical_puts/contracts.csv`
- `reports/hypothetical_puts/model_prices.csv`
- `reports/hypothetical_puts/sensitivity.csv`
- `reports/hypothetical_put_data_quality.md`

Treasury feed years requested: 2016, 2017, 2018, 2019, 2022, 2023, 2024, 2025, 2026. Parsed yield rows: 2230.
