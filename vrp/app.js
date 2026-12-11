'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const fin = v => typeof v === 'number' && Number.isFinite(v);
  const num = (v, d = 1) => fin(v) ? v.toFixed(d) : '—';
  const minus = (v, d = 1) => fin(v) ? (v < 0 ? '−' : '') + Math.abs(v).toFixed(d) : '—';   // a real minus sign, no plus
  const signed = (v, d = 1) => fin(v) ? (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d) : '—';
  const text = (id, v) => { const el = $(id); if (el) el.textContent = v; };
  const cell = (v, cls = '') => `<td${cls ? ` class="${cls}"` : ''}>${esc(v)}</td>`;
  const tone = v => !fin(v) ? '' : v > 0 ? 'pos' : v < 0 ? 'neg' : '';
  const get = async url => { try { const r = await fetch(url, {cache: 'no-store'}); if (!r.ok) throw new Error(r.status); return await r.json(); } catch (e) { return null; } };
  const C = {ink: '#162623', muted: '#5d6e67', green: '#17644e', red: '#a34036', amber: '#996317', blue: '#4067a7', line: '#d9dfd8', shade: 'rgba(23,100,78,0.10)'};
  const narrow = window.innerWidth < 700;   // on a phone the legend goes under the chart
  const layout = extra => Object.assign({margin: {l: 52, r: 18, t: 10, b: 40}, paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
    font: {family: 'Inter, ui-sans-serif, system-ui, sans-serif', size: 12, color: C.ink}, hovermode: 'x unified',
    legend: narrow ? {orientation: 'h', x: 0, y: -0.16, yanchor: 'top', font: {size: 10}} : {orientation: 'h', y: 1.12, x: 0},
    xaxis: {gridcolor: C.line, linecolor: C.line}, yaxis: {gridcolor: C.line, zerolinecolor: '#9ca99e'}}, extra);
  const cfg = {displayModeBar: false, responsive: true};

  (async () => {
    const [s, orders, history] = await Promise.all([get('site.json'), get('../open_orders.json'), get('history.json')]);
    if (!s) { $('status').className = 'notice warning'; $('status').innerHTML = '<span class="status-dot"></span><div><strong>No data yet</strong><p>site.json is missing. The nightly Action writes it.</p></div>'; return; }
    const t = s.tonight;
    const selling = (t.orders || []).length > 0;

    // ---- header and status
    text('h-decision', t.decision); text('h-vix', num(t.vix)); text('h-rv', num(t.rv21)); text('h-v3', num(t.vix3m));
    text('h-date', t.last_bar); text('h-run', t.run_at_ny + ' NY' + (t.early ? ' (early)' : ''));
    $('status').className = 'notice' + (selling ? '' : ' warning');
    $('status').innerHTML = `<span class="status-dot"></span><div><strong>${esc(t.decision)} for ${esc(t.session)}</strong><p>${esc(t.reason)}.</p></div>`;

    // ---- tonight's numbers
    text('m-decision', t.decision); text('m-reason', t.reason);
    text('m-gap', signed(t.vix - t.rv21) + ' pts');
    text('m-gap-note', `VIX ${num(t.vix)} vs SPY realised ${num(t.rv21)} → ${t.rich ? 'insurance is expensive' : 'insurance is cheap'} (${num(t.vix / 16, 2)}% vs ${num(t.rv21 / 16, 2)}% a day)`);
    text('m-curve', t.calm ? 'Calm' : 'Inverted');
    text('m-curve-note', `VIX ${num(t.vix)} vs VIX3M ${num(t.vix3m)} → ${t.calm ? 'short-term insurance is cheaper than 3-month, normal' : 'short-term insurance costs more, people are scared'}`);
    text('m-dip', t.dip ? 'Yes' : 'No');
    text('m-dip-note', `2-day RSI ${num(t.rsi2)} (dip under 10), SPY ${num(t.spy_close, 2)} vs 200-day ${num(t.sma200, 2)}`);
    $('order-json').textContent = JSON.stringify(orders == null ? t.orders : orders, null, 2);
    const pill = $('order-pill'); pill.textContent = selling ? `${t.orders.length} orders` : 'no orders'; pill.className = 'pill ' + (selling ? 'good' : '');

    // ---- history table
    const hb = document.querySelector('#history tbody');
    hb.innerHTML = (history || []).slice().reverse().map(h => `<tr>${cell(h.run_at_ny)}${cell(h.session)}${cell(num(h.spy_close, 2))}${cell(num(h.vix))}${cell(num(h.rv21))}${cell(num(h.vix3m))}${cell(h.decision, (h.orders || []).length ? 'pos' : '')}${cell(h.reason)}</tr>`).join('');

    if (!window.Plotly) return;

    // ---- VIX vs realised, last three years, with the "would sell" days shaded
    const ch = s.chart;
    const sellDays = ch.dates.map((d, i) => (fin(ch.vix[i]) && fin(ch.rv[i]) && fin(ch.v3[i]) && ch.vix[i] > ch.rv[i] && ch.vix[i] < ch.v3[i]) ? 1 : 0);
    const top = Math.max(...ch.vix.filter(fin), ...ch.rv.filter(fin)) * 1.05;
    Plotly.newPlot('vol-chart', [
      {x: ch.dates, y: sellDays.map(v => v ? top : 0), mode: 'lines', line: {width: 0, shape: 'hv'}, fill: 'tozeroy', fillcolor: C.shade, name: 'Rule would sell', hoverinfo: 'skip'},
      {x: ch.dates, y: ch.vix, mode: 'lines', line: {color: C.green, width: 1.6}, name: 'VIX (price of insurance)', hovertemplate: '%{y:.1f}'},
      {x: ch.dates, y: ch.rv, mode: 'lines', line: {color: C.ink, width: 1.3}, name: 'SPY realised, last 21 days', hovertemplate: '%{y:.1f}'},
      {x: ch.dates, y: ch.v3, mode: 'lines', line: {color: C.amber, width: 1, dash: 'dot'}, name: 'VIX3M', hovertemplate: '%{y:.1f}'},
    ], layout({height: 520, bargap: 0, yaxis: {title: {text: 'Annualised volatility, %'}, gridcolor: C.line, range: [0, top]}}), cfg);

    // ---- VRP by year
    const v = s.vrp, ys = Object.keys(v.by_year), gs = ys.map(y => v.by_year[y]);
    text('vrp-caption', `Each bar: the average, over that year's days, of VIX minus the realised volatility SPY showed over the next 21 sessions. Since ${v.since.slice(0, 4)} VIX was above what followed on ${v.positive}% of days, by ${num(v.mean)} points on average (${num(v.last_2y_mean)} over the last two years). Only 2008 is negative.`);
    Plotly.newPlot('vrp-chart', [{x: ys, y: gs, type: 'bar', marker: {color: gs.map(g => g >= 0 ? C.green : C.red)}, hovertemplate: '%{x}: %{y:.1f} pts<extra></extra>'}],
      layout({height: 300, hovermode: 'closest', showlegend: false, yaxis: {title: {text: 'VIX minus what followed, pts'}, gridcolor: C.line, zerolinecolor: C.ink}, xaxis: {type: 'category', linecolor: C.line, tickangle: -60}}), cfg);

    // ---- every-day test: table, takeaway, equity
    const ev = s.every_day, B = ev.buckets, m = s.model;
    const order = ['every', 'calm', 'calm_rich', 'rule'], extra = ['dip', 'skip_scared', 'skip_cheap'];
    const row = k => { const b = B[k], st = b.stats;
      return `<tr class="${k === 'rule' ? 'hl' : extra.includes(k) ? (k === extra[0] ? 'sub first' : 'sub') : ''}">${cell(b.label)}${cell(st.n)}${cell(st.share + '%')}${cell(st.win + '%')}${cell(signed(st.avg, 2) + '%', tone(st.avg))}${cell(num(st.sd))}${cell(minus(st.t))}${cell(signed(st.cagr) + '%', tone(st.cagr))}${cell(signed(st.max_dd) + '%', 'neg')}</tr>`; };
    document.querySelector('#variants tbody').innerHTML = order.map(row).join('') + extra.map(row).join('');
    text('model-caption', `Model, not real quotes. For each of the ${ev.days} days from ${ev.from} to ${ev.to} the spread is priced with Black-Scholes at the next open, the 1% put at ${m.iv_short} × VIX and the 6% put at ${m.iv_long} × VIX (lower puts cost more in real markets), less $${m.slip.toFixed(2)} a share per leg for the bid-ask and a $${m.fee.toFixed(2)} fee per contract per leg, and settled at SPY's close seven days later, which is the expiry the real order picks. "Swing" is the standard deviation of one spread's result, in % of max loss. The account columns sell a sixth of the normal size every day, because six spreads are open at once; that keeps the total risk the same as the live script's one spread (about 7% of the account, 14% after a dip). The t-stat is corrected for the overlap between neighbouring days (Newey-West). Starts in 2010 because VIX3M only goes back to late 2009.`);
    const R = B.rule.stats, E = B.every.stats, CR = B.calm_rich.stats, D = B.dip.stats, SC = B.skip_scared.stats, CH = B.skip_cheap.stats;
    const cmp = (a, b, more, less) => a > b ? more : a < b ? less : 'the same as';
    $('takeaway').innerHTML = `<strong>What I take from it.</strong> My rule made ${esc(signed(R.cagr))}% a year against ${esc(signed(E.cagr))}% for selling every day, with a drawdown of ${esc(signed(R.max_dd))}% against ${esc(signed(E.max_dd))}%. That is ${cmp(R.cagr, E.cagr, 'a little better', 'a little worse')}, not a different league, and I wouldn't call the gap proven. `
      + `The useful part is in the last three rows. The days the rule skips because insurance was cheap made ${esc(signed(CH.avg, 2))}% per spread, so nothing was lost by sitting out. `
      + `The scared days it skips paid ${esc(signed(SC.avg, 2))}% per spread, ${cmp(SC.avg, CR.avg, 'more than', 'less than')} the days it trades (${esc(signed(CR.avg, 2))}%), but with swings of ${esc(num(SC.sd))} against ${esc(num(CR.sd))}, so skipping them lowers risk, it doesn't add return. `
      + `The dip days were the best at ${esc(signed(D.avg, 2))}% per spread, but that is only ${D.n} days out of ${ev.days}.`;
    const cols = {every: C.muted, calm: C.amber, calm_rich: C.blue, rule: C.green};
    Plotly.newPlot('equity-chart', order.map(k => ({x: B[k].curve.x, y: B[k].curve.y, mode: 'lines', line: {color: cols[k], width: k === 'rule' ? 2 : 1.2}, name: B[k].label, hovertemplate: '$%{y:.2f}'})),
      layout({height: 340, yaxis: {type: 'log', title: {text: 'Value of $1'}, gridcolor: C.line, tickvals: [0.8, 0.9, 1, 1.25, 1.5, 2], ticktext: ['$0.8', '$0.9', '$1', '$1.25', '$1.5', '$2']}}), cfg);

    // ---- by year
    const by = ev.rule_by_year, yy = Object.keys(by), yv = yy.map(y => by[y].acct_pct);
    const losers = yy.filter(y => by[y].acct_pct < 0).map(y => `${y} (${signed(by[y].acct_pct)}%)`);
    text('year-caption', `Account return of my rule in the every-day test, by the year the spreads expired. Losing years: ${losers.length ? losers.join(', ') : 'none'}. In 2018 and 2022 the market fell in waves, and between the waves VIX looked expensive enough to sell again.`);
    Plotly.newPlot('year-chart', [{x: yy, y: yv, type: 'bar', marker: {color: yv.map(x => x >= 0 ? C.green : C.red)}, hovertemplate: '%{x}: %{y:.1f}%<extra></extra>'}],
      layout({height: 300, hovermode: 'closest', showlegend: false, yaxis: {title: {text: 'Account return, %'}, gridcolor: C.line, zerolinecolor: C.ink}, xaxis: {type: 'category', linecolor: C.line}}), cfg);

    // ---- worst weeks
    const maxOne = 100 * m.risk_per_contract, wl = ev.worst.map(w => w.acct_pct);
    text('worst-caption', `What losing looks like for the live script, which holds one spread at a time. A spread can lose at most about 5% of SPY per contract, which is about ${num(maxOne, 0)}% of the account, or ${num(2 * maxOne, 0)}% with two contracts after a dip. The worst week here cost ${signed(Math.min(...wl))}%. ${ev.worst.filter(w => w.dip).length} of these ${ev.worst.length} are weeks with two contracts after a dip, where the dip kept going, so doubling is where the biggest losses come from. Without the bought put the same weeks would have cost more.`);
    document.querySelector('#worst tbody').innerHTML = ev.worst.map(w => `<tr>${cell(w.in)}${cell(w.out)}${cell(num(w.spy_in, 2))}${cell(num(w.spy_out, 2))}${cell(num(w.vix))}${cell(num(w.rv))}${cell(w.qty + (w.dip ? ' (dip)' : ''))}${cell(signed(w.pnl_pct) + '%', 'neg')}${cell(signed(w.acct_pct) + '%', 'neg')}</tr>`).join('');

    // ---- one path: why the first backtest was replaced
    const P = s.one_path, prow = (name, st, hl) => `<tr class="${hl ? 'hl' : ''}">${cell(name)}${cell(st.n)}${cell(signed(st.cagr) + '%', tone(st.cagr))}${cell(signed(st.max_dd) + '%', 'neg')}${cell(minus(st.t))}</tr>`;
    document.querySelector('#path-table tbody').innerHTML =
      prow('First version (settles five sessions after the signal): every week', P.five_sessions.every) + prow('First version: my rule', P.five_sessions.rule, true) +
      prow('Holding period of the real order (seven days): every week', P.week.every) + prow('Holding period of the real order: my rule', P.week.rule, true);
    const f = P.five_sessions, w7 = P.week;
    text('path-caption', `My first backtest followed one path, the way the live script trades: sell, wait for expiry, check again. It said my rule made ${signed(f.rule.cagr)}% a year against ${signed(f.every.cagr)}% for selling every week. Then I noticed it settled a day earlier than the order I actually send. With the right holding period the same test says ${signed(w7.rule.cagr)}% against ${signed(w7.every.cagr)}%. A ranking that ${(f.rule.cagr - f.every.cagr) * (w7.rule.cagr - w7.every.cagr) < 0 ? 'flips' : 'moves this much'} when the week shifts by one day is mostly luck in which days get picked, so I stopped using it and built the every-day table above. The live script still holds one spread at a time, so its own record will be one of these lucky or unlucky paths, and I should judge it against the every-day numbers.`);

    // ---- real-price check
    const r = s.real_check, rows = ['SPY with dividends', 'PUT, always', 'PUT, only in contango'];
    document.querySelector('#real-table tbody').innerHTML = rows.map(k => `<tr class="${k.includes('contango') ? 'hl' : ''}">${cell(k)}${cell(signed(r[k].cagr) + '%', tone(r[k].cagr))}${cell(num(r[k].vol) + '%')}${cell(signed(r[k].max_dd) + '%', 'neg')}</tr>`).join('');
    text('real-caption', `${r._period[0]} to ${r._period[1]}. "Only in contango" holds the index on days that started with VIX below VIX3M and T-bills otherwise; switching a monthly put in and out daily isn't something you could really trade, so read it as a rough check. Selling puts all the time earned less than SPY with a similar crash. Skipping the scared days kept most of the return with a third less volatility and a much smaller drawdown. That's the reason for the calm check, but the real-price evidence is much weaker than "selling puts beats the market", and I'm not claiming that.`);
  })();
})();
