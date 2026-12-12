// Runs the web page's engine (web/threestate.js) on the parity fixtures and prints the results as JSON.
// Used by test_js_parity.py; also handy on its own:  node tests/js_runner.js
const path = require("path");
const fs = require("fs");
const T = require(path.join(__dirname, "..", "web", "threestate.js"));
const fx = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures", "parity.json"), "utf8"));
const st = new T.Settings(fx.settings);
const t0 = Date.now();
const out = fx.cases.map((c) => {
  const deal = new T.Deal(c.deal);
  const qs = c.quotes.map((q) => new T.Quote(q.K, q.T, q.call, q.bid, q.ask, q.fwd, q.disc, q.rate, null, fx.h_floor));
  const pricesAtResearch = T.priceQuotes(st, deal, c.research.params, qs);
  const fit = T.calibrate(st, deal, qs);
  const wide = T.calibrate(st, deal, qs, null, 3, "wide");
  const q0 = qs[0];
  const extras = {
    iv: T.impliedVol(q0.mid, q0.fwd, q0.K, q0.T, q0.disc, q0.call),
    delta: T.delta(st, deal, c.research.params, q0.K, q0.T, q0.call, q0.rate),
    state: T.state(st, deal, c.research.params, 0.25),
    dist: T.distribution(st, deal, c.research.params, 0.5, [0.5, 0.8, 1.0, 1.2].map((m) => m * deal.spot)),
  };
  return { pricesAtResearch, objective: fit.cost, params: fit.vals, summary: fit.summary(), wideObjective: wide.cost,
    wideParams: wide.vals, extras };
});
process.stdout.write(JSON.stringify({ seconds: (Date.now() - t0) / 1000, cases: out }));
