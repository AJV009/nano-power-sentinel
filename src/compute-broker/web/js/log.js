/** Log screen: the usage log (kind filter, search, paging) and the scheduler's decisions. */
import { h } from './ui.js';
import { get } from './api.js';
import { hhmm, dayLabel, zoned } from './fmt.js';

const GOOD = ['sleep', 'lease_ready', 'wake_sent'], BAD = ['lease_refused', 'sleep_refused', 'lease_lost'];
const kindClass = (k) => (GOOD.includes(k) ? 'ok' : BAD.includes(k) ? 'bad' : k.includes('would') ? 'warn' : k === 'owner_sleep' ? 'acc' : '');
const parse = (v) => { if (typeof v !== 'string') return v; try { return JSON.parse(v); } catch (e) { return null; } };

function decisionCard(ctx, d) {
  // GET /decisions returns parsed `decision`, `applied` {granted, paused, resumed}, `rejected` [[what, why]]
  const pick = (k) => (d[k] !== undefined ? d[k] : parse(d[k + '_json']));
  const dec = pick('decision') || {}, rej = pick('rejected') || [], applied = pick('applied') || {};
  const grant = Array.isArray(applied) ? applied : applied.granted || applied.grant || [];
  const paused = (!Array.isArray(applied) && applied.paused) || [], resumed = (!Array.isArray(applied) && applied.resumed) || [];
  return h('div', { class: 'dec' },
    h('div', { class: 'head' }, h('span', { text: dayLabel(d.ts, ctx.tz) + ' ' + hhmm(d.ts, ctx.tz) }),
      h('span', { class: 'pill ' + (d.source === 'claude' ? 'acc' : ''), text: d.source === 'claude' ? 'Claude' : d.source || 'rule' }),
      h('span', { text: d.trigger || '' })),
    h('div', { class: 'reasons', text: dec.reasons || { rule: 'Fixed rule (no Claude run)', owner: 'Your action from the dashboard' }[d.source] || 'No reason recorded' }),
    grant.length ? h('div', { class: 'muted', text: 'Granted: ' + grant.join(', ') }) : null,
    paused.length ? h('div', { class: 'muted', text: 'Paused: ' + paused.join(', ') }) : null,
    resumed.length ? h('div', { class: 'muted', text: 'Resumed: ' + resumed.join(', ') }) : null,
    dec.ask_owner ? h('div', { class: 'pill acc', text: 'Asked you: ' + dec.ask_owner }) : null,
    ...(Array.isArray(rej) ? rej : []).map((r) => h('div', { class: 'rej', text: 'Rejected ' + (Array.isArray(r) ? r.join(': ') : JSON.stringify(r)) })));
}

export function create(ctx) {
  let seg = 'log', kind = '', q = '', rows = [], kinds = [], next = null, timer = 0;
  const bar = h('div'), body = h('div', { class: 'card' });
  const el = h('div', null, bar, body);

  const search = h('input', { class: 'search', type: 'search', placeholder: 'Search the log', 'aria-label': 'Search the log',
    oninput: (e) => { q = e.target.value; clearTimeout(timer); timer = setTimeout(() => loadLog(true), 300); } });
  const kindBar = h('div', { class: 'chips' });
  const segBar = h('div', { class: 'seg', style: { marginBottom: '12px' } });
  bar.append(segBar, search, kindBar);

  function drawBar() {
    segBar.replaceChildren(
      h('button', { text: 'Usage log', 'aria-pressed': String(seg === 'log'), onclick: () => { seg = 'log'; drawBar(); loadLog(true); } }),
      h('button', { text: 'Scheduler', 'aria-pressed': String(seg === 'dec'), onclick: () => { seg = 'dec'; drawBar(); loadDec(); } }));
    search.hidden = kindBar.hidden = seg !== 'log';
    kindBar.replaceChildren(...[''].concat(kinds).map((k) => h('button', { class: 'chip', 'aria-pressed': String(k === kind),
      text: k || 'All', onclick: () => { kind = k; drawBar(); loadLog(true); } })));
  }
  async function loadLog(reset) {
    const qs = 'log?n=60' + (kind ? '&kind=' + encodeURIComponent(kind) : '') + (q ? '&q=' + encodeURIComponent(q) : '') +
      (!reset && next ? '&before=' + next : '');
    const r = await get(qs);
    if (!r.ok) { body.replaceChildren(h('div', { class: 'empty', text: 'The log could not be loaded' })); return; }
    rows = reset ? r.data.rows : rows.concat(r.data.rows);
    next = r.data.next;
    if (r.data.kinds.join() !== kinds.join()) { kinds = r.data.kinds; drawBar(); }
    drawLog();
  }
  function drawLog() {
    if (!rows.length) { body.replaceChildren(h('div', { class: 'empty', text: q || kind ? 'Nothing matches' : 'Nothing logged yet' })); return; }
    const kids = []; let lastDay = '';
    for (const r of rows) {
      const day = dayLabel(r.ts, ctx.tz), z = zoned(ctx.now(), ctx.tz), t = zoned(r.ts, ctx.tz);
      if (day !== lastDay) { lastDay = day; kids.push(h('div', { class: 'day', text: (t.d === z.d && t.m === z.m ? 'Today · ' : '') + day })); }
      kids.push(h('div', { class: 'lg' }, h('span', { class: 't', text: hhmm(r.ts, ctx.tz) }),
        h('div', { class: 'd' }, h('span', { class: 'pill ' + kindClass(r.kind), text: r.kind }), ' ',
          r.who ? h('span', { class: 'who', text: r.who }) : null, r.detail)));
    }
    if (next) kids.push(h('button', { class: 'pill-btn more', text: 'Older', onclick: () => loadLog(false) }));
    body.replaceChildren(...kids);
  }
  async function loadDec() {
    const r = await get('decisions?n=50');
    if (r.status === 404) { body.replaceChildren(h('div', { class: 'empty', text: 'The queue scheduler is not switched on yet' })); return; }
    const list = r.ok && r.data ? (Array.isArray(r.data) ? r.data : r.data.decisions || []) : [];
    body.replaceChildren(...(list.length ? list.map((d) => decisionCard(ctx, d)) : [h('div', { class: 'empty', text: 'No scheduling decisions yet' })]));
  }
  return { el, show: () => { drawBar(); seg === 'log' ? loadLog(true) : loadDec(); } };
}
