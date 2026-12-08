# Market-price data quality

The filings database was opened read-only. Its SHA256 is still `eeed927be0ffadb479ee79e848d3f2478dd71c320def2f29f70674fbe573b919`. No quote was written into it. No missing bid or ask was filled in. An expiration payoff was not stored as a premium.

## Where quotes were sought

| Source | Result |
| --- | --- |
| Local `option_quotes.sqlite` | No chain quotes stored. |
| Theta Terminal at `127.0.0.1:25503` | Connection refused. Not queried further. |
| WRDS / OptionMetrics | No `~/.pgpass` and no `WRDS_USERNAME`. Not queried. |
| Cboe DataShop file | No local file. Not queried. |
| Public DoltHub `option_chain` | The only source that returned bid and ask rows. |

The DoltHub query was an exact date match on `act_symbol` and `date`. Range queries and `DESCRIBE` timed out in earlier probes and were not used for scoring. A timeout is not recorded as an empty chain.

## The 15 research targets

| Target | Valuation date | Consideration | Lookup |
| --- | --- | --- | --- |
| HBNC | 2016-03-14 | cash | Timed out. Not treated as empty. |
| OKE | 2017-02-02 | stock | Timed out. Not treated as empty. |
| TSN | 2017-05-01 | cash | Timed out. Not treated as empty. |
| EVFM | 2018-01-18 | stock | Completed. 0 rows. |
| LLY | 2019-01-08 | cash | Completed. 0 rows. |
| GABC | 2019-02-25 | stock | Completed. 0 rows. |
| FULT | 2022-03-03 | stock | Timed out. Not treated as empty. |
| CNR | 2022-03-08 | cash | Timed out. Not treated as empty. |
| CVS | 2023-02-09 | cash | Timed out. Not treated as empty. |
| EXR | 2023-04-04 | stock | Timed out. Not treated as empty. |
| MGRC | 2024-01-30 | stock | Timed out. Not treated as empty. |
| GILD | 2024-02-13 | cash | Completed. 0 rows. A later retry timed out; the completed empty result stands. |
| SSTK | 2025-01-08 | stock | Timed out. Not treated as empty. |
| AVO | 2026-01-16 | stock | Completed. 0 rows. |
| GILD | 2026-02-24 | cash | 20 put rows returned and scored. |

## What was scored and what was left out

Scored: 20 GILD puts, quote date 2026-02-24, announcement 2026-02-23, cash offer $115, downside $151.40, spot $147.64, realized volatility 0.3189. Zero of those 20 were excluded. Each had a positive bid, an ask at or above the bid, a strike, an expiration after the quote date, a same-day stock close, 20 prior closes, and a Treasury yield on the quote date.

Not scored:

- Nine targets whose lookup timed out. No contract rows exist for them in this run.
- Four targets whose lookup completed with zero rows, plus the 2024 GILD date.
- Every stock acquisition. No stock-deal quote came back. Those eight deals also have no stored acquirer price, so DealRadar would have had no dollar consideration even if a quote had been retrieved. No acquirer price was invented.
- The rest of the GILD chain. The successful query was limited to puts with strikes from 110 through 147 and to 20 rows.
- Calls. None were priced.

## Quote quality

Median bid/ask spread on the 20 puts: $1.61. Median midpoint: $2.55. The midpoint is the reference, and a spread that wide means the reference itself is noisy. The vendor `vol` field was not selected and was not used as model volatility.

## Assumptions held out of sample

Close probability 0.70, pending-stock probability 0.60, and 180 days to the expected close were taken from the earlier hypothetical-put experiment. They were not chosen by searching for a smaller error on these 20 midpoints. The downside is the stored close before the announcement, labeled as that experiment’s downside, not as a filing break price.

Rates are the US Treasury par yield on 2026-02-24: 3.72% for the 1-month bill on contracts of 1 to 45 days, and 3.73% for the 2-month bill on contracts of 46 to 75 days. No nearby maturity was substituted.
