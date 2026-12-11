# Final project: sell SPY insurance only when it's expensive (FINTECH 535)

Page: https://jamesgao2003.github.io/option-surface-lab/vrp/

After every close the GitHub Action (`.github/workflows/nightly-orders.yml`) runs `vrp/plan.py`. It is scheduled three times (21:47, 00:17 and 03:00 UTC)
because GitHub starts scheduled jobs late; each run replaces the one before.
It updates VIX and VIX3M (Cboe, Yahoo for the newest day) and SPY daily bars (Yahoo), then checks the last close:

- rich: VIX above SPY's 21-session realised volatility (annualised, so the two compare directly)
- calm: VIX below VIX3M
- dip: 2-day RSI under 10 with SPY above its 200-day average (the Checkpoint 1 signal)

Rich and calm, and no spread still open: two Sanji orders for the next session, a one-week SPY put spread
(BUY put `pct:-6`, SHT put `pct:-1`, expiry `7DTE+`, both market orders, SPY conid 756733). Two contracts on a dip, one otherwise.
If `mkt/positions.json` shows SPY shares (a short put that was assigned), the one order is to sell them at the open.
Anything else: `open_orders.json` is `[]` and the reason is in `vrp/history.json`.

The same script prices the spread for every day since 2010 with Black-Scholes (VIX as the input), compares the days each version
of the rule would have sold on, and writes `vrp/site.json` for the page, plus a check against Cboe's real-price PUT index.
A single sell-wait-sell path is kept only to show why it was dropped (its ranking flips when the week shifts by a day). Standard library only.

Run it by hand: `python vrp/plan.py`.
