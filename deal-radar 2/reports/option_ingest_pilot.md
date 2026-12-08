# Historical option availability

This pilot asked for option quotes on five verified acquisition targets. It did not invent a bid or an ask, and it did not write to the filings database.

Verified target filings: 749. Distinct target tickers: 403.

## Providers

- ThetaData: Theta Terminal is not listening on 127.0.0.1:25503. The free end-of-day feed requires that terminal and a ThetaData account. No quote was requested and none was stored.
- OptionMetrics: No WRDS username or ~/.pgpass is configured. OptionMetrics was not queried.
- Cboe DataShop: No Cboe DataShop file is on disk. The historical product is not a free API, so it was not queried.

## Pilot targets

| Ticker | Announcement | Terms | Valuation date | Date source | Contracts returned |
| --- | --- | --- | --- | --- | ---: |
| VIA | 2024-01-02 | cash | 2024-01-03 | calendar day after the announcement; no stored stock session | 0 |
| ANSS | 2024-01-16 | stock | 2024-01-17 | calendar day after the announcement; no stored stock session | 0 |
| MGRC | 2024-01-29 | stock | 2024-01-30 | historical_stock_prices | 0 |
| GILD | 2024-02-12 | cash | 2024-02-13 | historical_stock_prices | 0 |
| FREE | 2024-02-13 | cash | 2024-02-14 | calendar day after the announcement; no stored stock session | 0 |

## Counts

| Measure | Count |
| --- | ---: |
| Acquisition targets matched to a returned contract | 0 |
| Target tickers with at least one valid quote | 0 |
| Contracts retrieved | 0 |
| Valid contracts stored | 0 |
| Valid out-of-the-money puts | 0 |
| Valid cash-acquisition contracts | 0 |
| Valid stock-acquisition contracts | 0 |

## Excluded

| Reason | Count |
| --- | ---: |
| Theta Terminal is not listening on 127.0.0.1:25503. The free end-of-day feed requires that terminal and a ThetaData account. No quote was requested and none was stored. | 5 |

## Backtest

Evaluated contracts: 0. Excluded quotes: 0.
No historical contract was scored.

The filings database tables were unchanged. Comparison rows, if any, are in the option quote database only.
