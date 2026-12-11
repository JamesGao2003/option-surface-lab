# Final project: sell SPY insurance only when it's expensive (FINTECH 535)

Page: https://jamesgao2003.github.io/option-surface-lab/vrp/

Every night at 10 PM New York the GitHub Action (`.github/workflows/nightly-orders.yml`) runs `vrp/plan.py`.
It updates VIX and VIX3M (Cboe, Yahoo for the newest day) and SPY daily bars (Yahoo), then checks the last close:

- rich: VIX above SPY's 21-session realised volatility (annualised, so the two compare directly)
- calm: VIX below VIX3M
- dip: 2-day RSI under 10 with SPY above its 200-day average (the Checkpoint 1 signal)

Rich and calm, and no spread still open: two Sanji orders for the next session, a one-week SPY put spread
(BUY put `pct:-6`, SHT put `pct:-1`, expiry `7DTE+`, both market orders, SPY conid 756733). Two contracts on a dip, one otherwise.
Anything else: `open_orders.json` is `[]` and the reason is in `vrp/history.json`.

The same script re-runs the rule on 2010–now with Black-Scholes prices (VIX as the input) and writes `vrp/site.json` for the page,
plus a check against Cboe's real-price PUT index. Standard library only.

Run it by hand: `python vrp/plan.py`.
