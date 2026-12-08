# Hypothetical put data quality

No historical option contract or quote was added. Outcome dates were stored beside the contracts and were not used as model inputs.

| Ticker | Announcement | Valuation | Terms | Spot | Stored consideration | Pre-announcement close |
| --- | --- | --- | --- | ---: | --- | ---: |
| HBNC | 2016-03-11 | 2016-03-14 | cash | 10.3467 | 17.5 | 10.6178 |
| OKE | 2017-02-01 | 2017-02-02 | stock | 55.5600 | 0.985 | 55.1100 |
| TSN | 2017-04-28 | 2017-05-01 | cash | 63.8700 | 40.25 | 64.6100 |
| EVFM | 2018-01-17 | 2018-01-18 | stock | 22725.0000 | 515.0 | 20700.0000 |
| LLY | 2019-01-07 | 2019-01-08 | cash | 116.3400 | 235.0 | 114.6600 |
| GABC | 2019-02-22 | 2019-02-25 | stock | 30.8700 | 0.6629 | 31.6000 |
| FULT | 2022-03-02 | 2022-03-03 | stock | 17.7400 | 0.7974 | 17.3900 |
| CNR | 2022-03-07 | 2022-03-08 | cash | 34.7900 | 24.65 | 35.9200 |
| CVS | 2023-02-08 | 2023-02-09 | cash | 90.0700 | 39.0 | 85.9800 |
| EXR | 2023-04-03 | 2023-04-04 | stock | 160.1700 | 0.895 | 162.9300 |
| MGRC | 2024-01-29 | 2024-01-30 | stock | 126.4300 | 2.8211 | 111.7500 |
| GILD | 2024-02-12 | 2024-02-13 | cash | 73.5300 | 32.5 | 73.6700 |
| SSTK | 2025-01-07 | 2025-01-08 | stock | 30.6700 | 9.17 | 30.0500 |
| AVO | 2026-01-15 | 2026-01-16 | stock | 12.4400 | 0.979 | 12.7000 |
| GILD | 2026-02-23 | 2026-02-24 | cash | 147.6400 | 115.0 | 151.4000 |

## Missing inputs

| Reason | Contracts |
| --- | ---: |
| No 2-month Treasury par yield was published on or before the valuation date. | 12 |

Acquirer prices stored for these deals: 0. Stock deals therefore have no DealRadar price.
Bid and ask fields: empty on every row.
The live card's 4.5 percent rate was not used.

## Flags carried on the contracts

- No 2-month Treasury par yield was published on or before the valuation date.
- No acquirer price is stored, so the stock ratio has no dollar value and DealRadar is not priced.
- No acquirer price is stored, so the stock ratio has no dollar value and DealRadar is not priced. No 2-month Treasury par yield was published on or before the valuation date.
- No acquirer price is stored, so the stock ratio has no dollar value and DealRadar is not priced. The stored stock price is above 1000. The series may be on a pre-split scale.
- No acquirer price is stored, so the stock ratio has no dollar value and DealRadar is not priced. The stored stock price is above 1000. The series may be on a pre-split scale. No 2-month Treasury par yield was published on or before the valuation date.
- The stored cash figure is below the valuation-date close.
- The stored cash figure is below the valuation-date close. No 2-month Treasury par yield was published on or before the valuation date.
