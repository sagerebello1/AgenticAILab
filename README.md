# Deal Radar

Research on pricing options when a company has agreed to be bought. Not investment advice.

When a takeover is pending, the stock is not a normal stock. By the time an option expires, the deal has closed and the stock is worth the offer, the deal has broken and the stock has fallen, or the deal is still pending. Deal Radar prices the option as a mix of those three. The chance the deal closes comes from the stock price. The other settings start from 502 US deals agreed from 2004 to 2018, then move only as far as that day's option quotes require.

## Run the board

The current app is in `takeover-options/`. It lists pending US deals with the chance each one closes, the price the stock falls to if the deal breaks, and the expected wait.

```bash
cd takeover-options
python3 -m http.server -d web 8000
```

Open http://localhost:8000. Python 3.8 or later. Nothing to install. The page reads `takeover-options/web/board.json`, which is already in this repo.

To rebuild that file from the latest end-of-day quotes:

```bash
cd takeover-options
python3 -m threestate board
```

The first rebuild takes about 10 minutes. Later runs on the same day take about a minute. Setup, the model, and the test numbers are in `takeover-options/README.md`.

## What the tests showed

On deals agreed from mid-2011 to 2018, after the model was fit only on earlier deals, Deal Radar's error was about 30% lower than a tuned volatility smile inside the quoted strikes, and about a third lower beyond them. A straight line between neighboring quotes nearly matched it. Yesterday's quote was better when a contract had just been quoted. Deals from 2022 to 2026 showed no advantage.

A separate check priced 20 Gilead (GILD) puts from 24 February 2026 with Deal Radar, Black–Scholes, and a binomial tree. Black–Scholes and the tree were closer to the traded price. That was one cash deal on one day, using fixed probabilities rather than a fit to that day's quotes.

Use Deal Radar for a strike or expiry the market did not quote, and for the close chance, the fallback, and the wait. Do not use it to override a fresh quote.

## Folders

| Folder | What it is |
| --- | --- |
| `takeover-options/` | The current board and the three-state model |
| `docs/` | Pages published from this repo |
| `deal-radar 2/`, `deal-radar 4/` | Earlier local prototypes |
