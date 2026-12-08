# Three-model data availability

Counted from the local filings database and the option-quote file. No contract was created, and no quote was filled in.

| Measure | Count |
| --- | ---: |
| Verified acquisition targets | 749 |
| Distinct target tickers | 403 |
| Cash terms with an offer | 122 |
| Stock terms with a ratio | 31 |
| Mixed terms with both pieces | 2 |
| Closed, as later recorded | 234 |
| Terminated, as later recorded | 14 |
| Unresolved | 501 |
| Outcome date stored | 248 |
| A stock session after the announcement | 238 |
| That session also has 20 earlier closes | 235 |
| Terms plus that price history | 15 |
| Actual listed option contracts | 0 |
| Historical option quotes | 0 |
| Research contracts stored | 0 |
| Risk-free rate rows | 0 |

No actual listed contract can be scored against a historical option quote. Theoretical and realized-payoff tests still require a labeled contract and the missing inputs above. Results would be inconclusive until that sample exists.

## Still missing before any contract can be scored

- No listed option contract, strike, or expiration is stored.
- No historical option bid or ask is stored.
- No risk-free rate is stored. The 4.5% figure on the live card is not copied in.
- No downside, days to the expected close, close probability, or pending probability is stored as a dated assumption.
- price_before is a stored stock close. It is not used as the downside.
- outcome_date is the later outcome date. It is not used as the expected close on the valuation date.

Stock prices already stored came from yahoo-chart rows already stored in historical_stock_prices.
A Treasury file is on disk: no.

Experiment A, the theoretical comparison, needs a labeled contract and the pricing inputs. Experiment B, the realized payoff, also needs the stock close on the expiration date. Experiment C, the market comparison, needs a valid historical bid and ask. Experiment C cannot run on this database today.
