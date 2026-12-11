"""Final project (FINTECH 535): sell insurance on the S&P 500, but only when it is expensive.

Every night after the close this script:
  1. updates VIX, VIX3M and SPY daily data (Cboe and Yahoo, history kept in vrp/data/)
  2. checks three things on the last close
       rich   VIX is above SPY's realised volatility over the last 21 sessions
       calm   VIX is below VIX3M (the curve is in contango, nobody is panicking)
       dip    SPY's 2-day RSI is under 10 while SPY is above its 200-day average
  3. writes the next session's orders to open_orders.json in the Sanji order language
       rich and calm, no spread open -> sell a one-week SPY put spread
                                        (short 1% below the open, long 6% below the open)
       ... and a dip as well        -> the same spread, two contracts instead of one
       SPY shares in the book       -> a short put was assigned at expiry: sell the shares at the open
       anything else                -> no order, and the reason goes in the log
  4. re-runs the same rule on history (2010 on, model prices) for the page

Outputs: open_orders.json, mkt/open_orders.json   (the orders)
         vrp/site.json                            (tonight's numbers + backtest, read by vrp/index.html)
         vrp/history.json                         (every night's decision)
         vrp/data/*.csv                           (price history, extended)

Standard library only, so the GitHub Action has nothing to install.
"""
import csv, json, math, statistics, sys, urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from statistics import NormalDist

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "vrp" / "data"
sys.path.insert(0, str(ROOT / "final"))
from plan_orders import ny_now, is_session, next_session  # same NYSE calendar as the wheel planner

RULE = {
    "symbol": "SPY",
    "conid": 756733,            # SPY at Interactive Brokers
    "rv_window": 21,            # sessions of daily returns for realised vol (about one month)
    "rsi_n": 2, "rsi_below": 10, "trend_avg": 200,   # the dip signal from my Checkpoint 1 thesis
    "short_pct": 1,             # short put 1% below the open
    "long_pct": 6,              # long put 6% below the open, so the most a spread can lose is about 5% of SPY
    "hold_days": 7,             # one week: the spread expires 7 calendar days after the session it is sold in
    "expiry": "7DTE+",          # Sanji token for that: the listed expiry nearest 7 days out with at least 7 days left
    "contracts_base": 1,
    "contracts_dip": 2,
}
# model assumptions for the backtest (no real option quotes in it)
MODEL = {
    "iv_short": 0.85,           # the 1% OTM put is priced at 0.85 x VIX (VIX sits above at-the-money vol)
    "iv_long": 1.10,            # the 6% OTM put at 1.10 x VIX (puts further down cost more: skew)
    "slip": 0.02,               # $ per share per leg lost to the bid/ask
    "fee": 0.65,                # $ per contract per leg
    "risk_per_contract": 0.07,  # one spread risks about 7% of a $50,000 account (5% of $700 x 100 = $3,500)
    "start": "2010-01-04",      # VIX3M only goes back to late 2009
}
N = NormalDist().cdf


# ---------------------------------------------------------------- data
def get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (student project; FINTECH 535)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode()


def read_series(name):
    p = DATA / name
    out = {}
    if p.exists():
        for r in list(csv.reader(p.read_text().splitlines()))[1:]:
            try:
                out[r[0]] = tuple(float(x) for x in r[1:]) if len(r) > 2 else float(r[1])
            except (ValueError, IndexError):
                pass
    return out


def write_series(name, data, header):
    rows = []
    for d in sorted(data):
        v = data[d]
        rows.append(d + "," + (",".join("%.4f" % x for x in v) if isinstance(v, tuple) else "%.4f" % v))
    (DATA / name).write_text(header + "\n" + "\n".join(rows) + "\n")


def cboe(index):
    out = {}
    for r in list(csv.reader(get("https://cdn.cboe.com/api/global/us_indices/daily_prices/%s_History.csv" % index).splitlines()))[1:]:
        try:
            m, d, y = r[0].split("/")
            out["%s-%s-%s" % (y, m.zfill(2), d.zfill(2))] = float(r[4])
        except (ValueError, IndexError):
            pass
    return out


def yahoo(symbol, rng="3mo"):
    """{date: (open, close)} from Yahoo's chart endpoint, prices as traded."""
    d = json.loads(get("https://query1.finance.yahoo.com/v8/finance/chart/%s?range=%s&interval=1d" % (symbol, rng)))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    day = lambda t: datetime.fromtimestamp(t - 5 * 3600, timezone.utc).strftime("%Y-%m-%d")
    return {day(t): (float(o), float(c)) for t, o, c in zip(d.get("timestamp") or [], q.get("open") or [], q.get("close") or [])
            if o is not None and c is not None}


def update_data(now, notes):
    """Extend the CSVs. A day's bar only counts once that session has closed (no half-finished intraday bars)."""
    done = lambda d: d < now.date().isoformat() or (d == now.date().isoformat() and now.hour * 60 + now.minute >= 16 * 60 + 30)
    vix, v3, spy = read_series("vix.csv"), read_series("vix3m.csv"), read_series("spy_daily.csv")
    if not spy:   # first run: start from the thesis tracker's SPY history
        for r in list(csv.reader((ROOT / "thesis" / "data" / "spy_daily.csv").read_text().splitlines()))[1:]:
            spy[r[0]] = (float(r[1]), float(r[2]))
    for name, store, cboe_name, ysym in (("VIX", vix, "VIX", "%5EVIX"), ("VIX3M", v3, "VIX3M", "%5EVIX3M")):
        try:
            got = cboe(cboe_name); store.update({d: v for d, v in got.items() if done(d)}); notes.append("%s: Cboe ok, last %s" % (name, max(got)))
        except Exception as e:
            notes.append("%s: Cboe failed (%s)" % (name, type(e).__name__))
        try:  # Cboe's file can lag a day; Yahoo fills the newest closes
            got = yahoo(ysym, "1mo"); new = {d: c for d, (o, c) in got.items() if done(d) and d not in store}
            store.update(new); notes.append("%s: Yahoo added %d day(s)" % (name, len(new)))
        except Exception as e:
            notes.append("%s: Yahoo failed (%s)" % (name, type(e).__name__))
    try:
        got = yahoo("SPY", "3mo"); spy.update({d: v for d, v in got.items() if done(d)}); notes.append("SPY: Yahoo ok")
    except Exception as e:
        notes.append("SPY: Yahoo failed (%s); using the saved history" % type(e).__name__)
    # drop any unfinished bar an earlier run may have saved
    for store in (vix, v3, spy):
        for d in [d for d in store if not done(d)]:
            del store[d]
    write_series("vix.csv", vix, "date,close"); write_series("vix3m.csv", v3, "date,close"); write_series("spy_daily.csv", spy, "date,open,close")
    return vix, v3, spy


# ---------------------------------------------------------------- signals
def build(vix, v3, spy):
    dates = sorted(spy)
    opn = [spy[d][0] for d in dates]; close = [spy[d][1] for d in dates]
    n = len(dates); w = RULE["rv_window"]
    lr = [None] + [math.log(close[i] / close[i - 1]) for i in range(1, n)]
    rv = [None] * n
    for i in range(w, n):
        rv[i] = statistics.stdev(lr[i - w + 1:i + 1]) * math.sqrt(252) * 100
    rsi = [None] * n; up = dn = 0.0; k = RULE["rsi_n"]
    for i in range(1, n):
        ch = close[i] - close[i - 1]
        up = (up * (k - 1) + max(ch, 0)) / k; dn = (dn * (k - 1) + max(-ch, 0)) / k
        if i >= 10:
            rsi[i] = 100.0 if dn == 0 else 100 - 100 / (1 + up / dn)
    sma = [None] * n; s = 0.0; t = RULE["trend_avg"]
    for i, c in enumerate(close):
        s += c
        if i >= t:
            s -= close[i - t]
        if i >= t - 1:
            sma[i] = s / t
    # carry VIX / VIX3M forward at most 3 days over gaps (holidays that differ between Cboe and NYSE)
    def aligned(src):
        out = [None] * n; last = None; age = 99
        for i, d in enumerate(dates):
            if d in src:
                last, age = src[d], 0
            else:
                age += 1
            out[i] = last if age <= 3 else None
        return out
    return {"dates": dates, "open": opn, "close": close, "rv": rv, "rsi": rsi, "sma": sma, "vix": aligned(vix), "v3": aligned(v3)}


def checks(S, i):
    vx, v3, rv, rsi, sma, c = S["vix"][i], S["v3"][i], S["rv"][i], S["rsi"][i], S["sma"][i], S["close"][i]
    rich = vx is not None and rv is not None and vx > rv
    calm = vx is not None and v3 is not None and vx < v3
    dip = rsi is not None and sma is not None and rsi < RULE["rsi_below"] and c > sma
    return rich, calm, dip


# ---------------------------------------------------------------- backtest (model prices)
def bs_put(S, K, T, r, v):
    d1 = (math.log(S / K) + (r + v * v / 2) * T) / (v * math.sqrt(T)); d2 = d1 - v * math.sqrt(T)
    return K * math.exp(-r * T) * N(-d2) - S * N(-d1)


def rates(S, tb):
    out = {}; last = 0.04
    for d in S["dates"]:
        last = tb.get(d, last); out[d] = last / 100
    return out


def spread(S, rate, i, old_hold=None):
    """The spread the rule would sell on the signal of day i: sold at the next open, settled at the close of the
    first session at least 7 calendar days later (what 7DTE+ picks). None if that day has not happened yet.
    old_hold=5 is my first version, which settled five sessions after the signal; kept only for the comparison on the page."""
    dates = S["dates"]; n = len(dates); j = i + 1
    if j >= n or S["vix"][i] is None:
        return None
    if old_hold:
        x = i + old_hold; T = (old_hold - 0.25) / 252
    else:
        exp = (date.fromisoformat(dates[j]) + timedelta(days=RULE["hold_days"])).isoformat()
        x = next((k for k in range(j, min(n, j + 12)) if dates[k] >= exp), None)
        T = (x - j + 0.75) / 252 if x is not None else None   # open of day j to close of day x, in trading days
    if x is None or x >= n:
        return None
    S0 = S["open"][j]; K1 = S0 * (1 - RULE["short_pct"] / 100); K2 = S0 * (1 - RULE["long_pct"] / 100)
    vx = S["vix"][i] / 100; r = rate[dates[i]]; width = K1 - K2
    credit = bs_put(S0, K1, T, r, vx * MODEL["iv_short"]) - bs_put(S0, K2, T, r, vx * MODEL["iv_long"]) - 2 * MODEL["slip"] - 2 * MODEL["fee"] / 100
    ST = S["close"][x]; paid = max(K1 - ST, 0) - max(K2 - ST, 0)
    rich, calm, dip = checks(S, i)
    return {"i": i, "x": x, "signal": dates[i], "in": dates[j], "out": dates[x], "spy_in": round(S0, 2), "spy_out": round(ST, 2),
            "vix": S["vix"][i], "rv": round(S["rv"][i], 1), "rich": rich, "calm": calm, "dip": dip,
            "credit_pct": round(100 * credit / width, 2), "pnl_pct": round(100 * (credit - paid) / width, 2)}


# who trades on which days: (key, label, does it sell, how many contracts)
BUCKETS = [
    ("every", "Every day, no filter", lambda t: True, lambda t: 1),
    ("calm", "Only when calm", lambda t: t["calm"], lambda t: 1),
    ("calm_rich", "Only when calm and rich", lambda t: t["calm"] and t["rich"], lambda t: 1),
    ("rule", "My rule: calm and rich, double after a dip", lambda t: t["calm"] and t["rich"], lambda t: RULE["contracts_dip"] if t["dip"] else RULE["contracts_base"]),
    ("dip", "The dip days on their own", lambda t: t["calm"] and t["rich"] and t["dip"], lambda t: 1),
    ("skip_scared", "Skipped by the rule: not calm", lambda t: not t["calm"], lambda t: 1),
    ("skip_cheap", "Skipped by the rule: calm but not rich", lambda t: t["calm"] and not t["rich"], lambda t: 1),
]
OVERLAP = 6   # a spread sold today is still open when the next five are sold


def every_day(S, tb):
    """The test that does not depend on which day you happen to start: price the spread for every day since 2010,
    then compare the days each version would have sold on. For the account numbers each day's spread is a sixth of
    the normal size, because six of them are open at once."""
    rate = rates(S, tb); dates = S["dates"]
    first = next(j for j, d in enumerate(dates) if d >= MODEL["start"])
    all_t = [t for t in (spread(S, rate, i) for i in range(first, len(dates))) if t]
    N_all = len(all_t); out = {}; daily = {}
    yrs = (date.fromisoformat(all_t[-1]["out"]) - date.fromisoformat(MODEL["start"])).days / 365.25
    for key, label, sells, contracts in BUCKETS:
        z = [contracts(t) * t["pnl_pct"] if sells(t) else 0.0 for t in all_t]     # one number per day, 0 on days it stays out
        picked = [(t, contracts(t)) for t in all_t if sells(t)]
        pn = [t["pnl_pct"] for t, q in picked]; qs = sum(q for t, q in picked)
        # t-stat on the daily series with a Newey-West correction, since neighbouring days hold overlapping spreads
        m = statistics.mean(z); e = [v - m for v in z]
        var = sum(v * v for v in e) / N_all
        for k in range(1, OVERLAP + 1):
            var += 2 * (1 - k / (OVERLAP + 1)) * sum(e[a] * e[a - k] for a in range(k, N_all)) / N_all
        tstat = m / math.sqrt(var / N_all) if var > 0 else None
        # the account: each spread books its result on the day it expires
        by_out = {}
        for t, q in picked:
            by_out[t["out"]] = by_out.get(t["out"], 0.0) + q / OVERLAP * MODEL["risk_per_contract"] * t["pnl_pct"] / 100
        eq = 1.0; peak = 1.0; mdd = 0.0; xs = [MODEL["start"]]; ys = [1.0]; by_year = {}
        for d in sorted(by_out):
            eq *= 1 + by_out[d]; peak = max(peak, eq); mdd = min(mdd, eq / peak - 1)
            xs.append(d); ys.append(round(eq, 4))
            by_year[d[:4]] = by_year.get(d[:4], 1.0) * (1 + by_out[d])
        keep = [a for a in range(len(xs)) if a % 5 == 0 or a == len(xs) - 1]       # every fifth point is plenty for a chart
        out[key] = {"label": label, "curve": {"x": [xs[a] for a in keep], "y": [ys[a] for a in keep]},
                    "stats": {"n": len(picked), "share": round(100 * len(picked) / N_all), "win": round(100 * sum(v > 0 for v in pn) / len(pn)),
                              "avg": round(sum(q * t["pnl_pct"] for t, q in picked) / qs, 2), "sd": round(statistics.stdev(pn), 1),
                              "worst": round(min(pn), 1), "t": round(tstat, 1) if tstat is not None else None,
                              "cagr": round(100 * (eq ** (1 / yrs) - 1), 1), "max_dd": round(100 * mdd, 1)}}
        daily[key] = {"by_year": {y: round(100 * (v - 1), 1) for y, v in sorted(by_year.items())},
                      "days_by_year": {y: sum(1 for t, q in picked if t["out"][:4] == y) for y in sorted(by_year)}}
    # the worst weeks the rule would have been in (by what they cost the account), one per cluster of neighbouring days
    worst = []
    size = lambda t: RULE["contracts_dip"] if t["dip"] else RULE["contracts_base"]
    for t in sorted((t for t in all_t if t["calm"] and t["rich"]), key=lambda t: size(t) * t["pnl_pct"]):
        if all(abs((date.fromisoformat(t["in"]) - date.fromisoformat(w["in"])).days) > 10 for w in worst):
            worst.append(dict({k: t[k] for k in ("in", "out", "spy_in", "spy_out", "vix", "rv", "dip", "pnl_pct")}, qty=size(t),
                              acct_pct=round(size(t) * MODEL["risk_per_contract"] * t["pnl_pct"], 1)))
        if len(worst) == 6:
            break
    return {"buckets": out, "rule_by_year": {y: {"acct_pct": v, "n": daily["rule"]["days_by_year"][y]} for y, v in daily["rule"]["by_year"].items()},
            "worst": worst, "days": N_all, "from": all_t[0]["signal"], "to": all_t[-1]["signal"]}


def backtest(S, tb, variant, old_hold=None):
    """One path, the way the live script trades: sell, wait for expiry, check again.
    variant: 'every' (a new spread as soon as the last one expires) or 'rule' (calm and rich, 2 contracts on a dip)."""
    rate = rates(S, tb); dates = S["dates"]; n = len(dates)
    trades = []; i = next(j for j, d in enumerate(dates) if d >= MODEL["start"])
    while i < n - 1:
        rich, calm, dip = checks(S, i)
        go = S["vix"][i] is not None if variant == "every" else (calm and rich)
        t = spread(S, rate, i, old_hold) if go else None
        if not t:
            i += 1; continue
        qty = RULE["contracts_dip"] if (variant == "rule" and dip) else RULE["contracts_base"]
        t["qty"] = qty; t["acct_pct"] = round(qty * MODEL["risk_per_contract"] * t["pnl_pct"], 2)
        trades.append(t)
        i = t["x"]                                # flat again at expiry; the next signal can trade the next morning
    return trades


def summarize(trades):
    if not trades:
        return {"n": 0}
    eq = [1.0]; peak = 1.0; mdd = 0.0
    for t in trades:
        eq.append(eq[-1] * (1 + t["acct_pct"] / 100)); peak = max(peak, eq[-1]); mdd = min(mdd, eq[-1] / peak - 1)
    yrs = (date.fromisoformat(trades[-1]["out"]) - date.fromisoformat(MODEL["start"])).days / 365.25
    a = [t["acct_pct"] for t in trades]
    return {"n": len(trades), "per_year": round(len(trades) / yrs, 1), "win": round(100 * sum(x > 0 for x in a) / len(a)),
            "avg_pnl_pct_width": round(statistics.mean(t["pnl_pct"] for t in trades), 1),
            "avg_acct_pct": round(statistics.mean(a), 2), "worst_acct_pct": round(min(a), 1),
            "t": round(statistics.mean(a) / statistics.stdev(a) * math.sqrt(len(a)), 1) if len(a) > 2 else None,
            "cagr": round(100 * (eq[-1] ** (1 / yrs) - 1), 1), "max_dd": round(100 * mdd, 1), "final": round(eq[-1], 3)}


def curve(trades):
    eq = 1.0; xs = [MODEL["start"]]; ys = [1.0]
    for t in trades:
        eq *= 1 + t["acct_pct"] / 100; xs.append(t["out"]); ys.append(round(eq, 4))
    return {"x": xs, "y": ys}


# ---------------------------------------------------------------- evidence that does not depend on my model
def vrp_history(S):
    """VIX on a day minus the volatility SPY actually showed over the next 21 sessions (both annualised, in points)."""
    w = RULE["rv_window"]; gaps = []
    for i in range(len(S["dates"]) - w):
        if S["dates"][i] >= "1993-01-01" and S["vix"][i] is not None and S["rv"][i + w] is not None:
            gaps.append((S["dates"][i], S["vix"][i] - S["rv"][i + w]))
    by_year = {}
    for d, g in gaps:
        by_year.setdefault(d[:4], []).append(g)
    g = [x for _, x in gaps]
    recent = [x for d, x in gaps if d >= (date.fromisoformat(gaps[-1][0]) - timedelta(days=730)).isoformat()]
    return {"mean": round(statistics.mean(g), 2), "positive": round(100 * sum(x > 0 for x in g) / len(g)), "n": len(g),
            "since": gaps[0][0], "through": gaps[-1][0], "last_2y_mean": round(statistics.mean(recent), 2),
            "by_year": {y: round(statistics.mean(v), 2) for y, v in sorted(by_year.items())}}


def cboe_put_check(S, put, tb):
    """Cboe's PUT index (sells a one-month at-the-money S&P 500 put every month, real prices) since 2010:
    held all the time, vs only on days that started in contango (in T-bills otherwise), vs SPY."""
    v3 = dict(zip(S["dates"], S["v3"])); vx = dict(zip(S["dates"], S["vix"]))
    divs = {}
    p = ROOT / "thesis" / "data" / "spy_div.csv"
    if p.exists():
        for r in list(csv.reader(p.read_text().splitlines()))[1:]:
            divs[r[0]] = float(r[1])
    spy = dict(zip(S["dates"], S["close"]))
    days = [d for d in sorted(put) if d >= MODEL["start"] and d in spy]
    rate = 0.0; res = {"PUT, always": [], "PUT, only in contango": [], "SPY with dividends": []}
    for a, b in zip(days, days[1:]):
        rate = tb.get(a, rate * 100) / 100 if a in tb else rate
        r_put = put[b] / put[a] - 1; r_bill = rate / 252
        calm = vx.get(a) is not None and v3.get(a) is not None and vx[a] < v3[a]
        res["PUT, always"].append(r_put)
        res["PUT, only in contango"].append(r_put if calm else r_bill)
        res["SPY with dividends"].append((spy[b] + divs.get(b, 0)) / spy[a] - 1)
    out = {}
    yrs = (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days / 365.25
    for k, rs in res.items():
        eq = 1.0; peak = 1.0; mdd = 0.0
        for r in rs:
            eq *= 1 + r; peak = max(peak, eq); mdd = min(mdd, eq / peak - 1)
        sd = statistics.stdev(rs) * math.sqrt(252)
        out[k] = {"cagr": round(100 * (eq ** (1 / yrs) - 1), 1), "vol": round(100 * sd, 1), "max_dd": round(100 * mdd, 1)}
    out["_period"] = [days[0], days[-1]]
    return out


# ---------------------------------------------------------------- tonight
def main():
    now = ny_now(); notes = []
    vix, v3, spy = update_data(now, notes)
    tb = {d: v for d, v in read_series("tbill_3m.csv").items()}
    put = read_series("cboe_put.csv")
    S = build(vix, v3, spy)
    i = len(S["dates"]) - 1
    last = S["dates"][i]
    rich, calm, dip = checks(S, i)
    today = now.date()
    session = today if (now.hour < 9 and is_session(today)) else next_session(today)
    # GitHub often starts a scheduled job hours late. A run that lands while the market is open plans the
    # next session before today's close exists, so it is marked early and the run after the close replaces it.
    mins = now.hour * 60 + now.minute
    early = is_session(today) and 9 * 60 <= mins < 16 * 60 + 30

    hist_path = ROOT / "vrp" / "history.json"
    history = json.loads(hist_path.read_text()) if hist_path.exists() else []
    # still holding last week's spread? (Sanji's positions.json first, my own order log as the backup)
    holding_until = None; shares = 0
    pos_path = ROOT / "mkt" / "positions.json"
    if pos_path.exists():
        try:
            for p in json.loads(pos_path.read_text()).get("positions", []) or []:
                if int(p.get("underlying", 0)) != RULE["conid"] or int(p.get("qty", 0)) == 0:
                    continue
                if p.get("contract") == "put" and str(p.get("expiry") or "9999") >= session.isoformat():
                    holding_until = p.get("expiry") or "open"
                elif p.get("contract") == "underlying":
                    shares += int(p["qty"])       # Sanji turns a short put that expires in the money into 100 shares
        except (ValueError, TypeError, AttributeError):
            pass
    if holding_until is None:
        for h in reversed(history):
            if h.get("orders") and h.get("until") and h["until"] >= session.isoformat() and h.get("session") != session.isoformat():
                holding_until = h["until"]; break

    orders = []
    qty = RULE["contracts_dip"] if dip else RULE["contracts_base"]
    if (today - date.fromisoformat(last)).days > 5:
        decision, reason = "NO ORDER", "the newest SPY bar is %s, more than five days old, so the inputs are stale" % last
    elif shares > 0:
        sid = session.isoformat()
        decision, reason = "SELL SHARES", "last week's short put was assigned, so the book holds %d SPY shares; sell them at the open and start again tomorrow" % shares
        orders = [{"id": "spy-vrp-shares-%s" % sid, "for": sid, "order_type": "mkt", "action": "SEL", "qty": shares,
                   "underlying": RULE["conid"], "contract": "underlying", "ref": "open"}]
    elif holding_until:
        decision, reason = "HOLD", "last week's spread is still open (until %s); one spread at a time" % holding_until
    elif not calm:
        decision, reason = "NO ORDER", "VIX %.1f is not below VIX3M %.1f: the curve is inverted, the market is scared, so no selling" % (S["vix"][i] or 0, S["v3"][i] or 0)
    elif not rich:
        decision, reason = "NO ORDER", "VIX %.1f is not above SPY's 21-day realised vol %.1f: insurance is cheap right now" % (S["vix"][i] or 0, S["rv"][i] or 0)
    else:
        decision = "SELL PUT SPREAD" + (" x2 (dip)" if dip else "")
        reason = "VIX %.1f > realised %.1f and VIX < VIX3M %.1f%s" % (S["vix"][i], S["rv"][i], S["v3"][i], "; plus a dip (RSI(2) %.1f), so two contracts" % S["rsi"][i] if dip else "")
        sid = session.isoformat()
        # two separate orders, both market so they fill together at the open (Sanji has no multi-leg tickets yet)
        orders = [
            {"id": "spy-vrp-long-%s" % sid, "for": sid, "order_type": "mkt", "action": "BUY", "qty": qty, "underlying": RULE["conid"],
             "contract": "put", "expiry": RULE["expiry"], "strike": "pct:-%d" % RULE["long_pct"], "ref": "open"},
            {"id": "spy-vrp-short-%s" % sid, "for": sid, "order_type": "mkt", "action": "SHT", "qty": qty, "underlying": RULE["conid"],
             "contract": "put", "expiry": RULE["expiry"], "strike": "pct:-%d" % RULE["short_pct"], "ref": "open"},
        ]
    until = (session + timedelta(days=RULE["hold_days"])).isoformat() if decision.startswith("SELL PUT SPREAD") else None
    if early:
        reason += ". Early run: the market was still open, so this uses the %s close and the run after today's close replaces it" % last

    txt = json.dumps(orders, indent=2) + "\n"
    (ROOT / "open_orders.json").write_text(txt)
    (ROOT / "mkt").mkdir(exist_ok=True)
    (ROOT / "mkt" / "open_orders.json").write_text(txt)

    tonight = {"run_at_ny": now.strftime("%Y-%m-%d %H:%M"), "last_bar": last, "session": session.isoformat(),
               "spy_close": round(S["close"][i], 2), "vix": S["vix"][i], "vix3m": S["v3"][i], "rv21": round(S["rv"][i], 1),
               "rsi2": round(S["rsi"][i], 1), "sma200": round(S["sma"][i], 2), "rich": rich, "calm": calm, "dip": dip, "early": early,
               "decision": decision, "reason": reason, "orders": orders, "until": until, "notes": notes}
    history = [h for h in history if h.get("session") != session.isoformat()]
    history.append({k: tonight[k] for k in ("run_at_ny", "session", "last_bar", "spy_close", "vix", "vix3m", "rv21", "rsi2", "rich", "calm", "dip", "early", "decision", "reason", "orders", "until")})
    hist_path.write_text(json.dumps(history[-400:], indent=1) + "\n")

    ev = every_day(S, tb)
    # one path, the way the live script really trades, with the holding period of the live order and with my first version's
    one_path = {h: {k: summarize(backtest(S, tb, k, old)) for k in ("every", "rule")} for h, old in (("week", None), ("five_sessions", 5))}
    w = 3 * 252
    site = {
        "tonight": tonight, "rule": RULE, "model": MODEL,
        "vrp": vrp_history(S),
        "every_day": ev, "one_path": one_path,
        "real_check": cboe_put_check(S, put, tb),
        "chart": {"dates": S["dates"][-w:], "vix": S["vix"][-w:], "rv": [round(x, 2) if x is not None else None for x in S["rv"][-w:]],
                  "v3": S["v3"][-w:], "spy": [round(x, 2) for x in S["close"][-w:]]},
    }
    (ROOT / "vrp" / "site.json").write_text(json.dumps(site, separators=(",", ":")) + "\n")
    print(json.dumps(tonight, indent=1))
    for k, v in ev["buckets"].items():
        print("%-12s" % k, v["stats"])
    print(one_path)
    print(site["vrp"]); print(site["real_check"])


if __name__ == "__main__":
    main()
