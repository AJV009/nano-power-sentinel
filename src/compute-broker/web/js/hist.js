/** History screen: range picker and the figures. Each figure says how it is worked out (tap the i). */
import { h } from './ui.js';
import { get } from './api.js';
import { lineChart, strip } from './charts.js';
import { timeline, hoursBars, dayBars } from './charts2.js';

const RANGES = [['24h', '24 hours'], ['7d', '7 days'], ['30d', '30 days'], ['90d', '90 days']];
const SECS = { '24h': 86400, '7d': 604800, '30d': 2592000, '90d': 7776000 };
const C = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)'];

const col = (pts, k, f = (v) => v) => pts.map((p) => [p.ts, p[k] == null ? null : f(p[k])]);
const has = (pts, k) => pts.some((p) => p[k] != null);
const NOTE_SRC = 'Checked every minute for 7 days; older ranges use hourly summaries kept for 400 days. A gap means the broker was not running.';

/** The figure list: id, title, note, draw(host, data) and whether it has anything to show. */
function figures(d, o) {
  const pts = d.points, u = d.usage;
  return [
    ['awake', 'Awake or asleep', 'Green when the box was awake at the check, dark when asleep. In hourly ranges, brighter = more of the hour awake. ' + NOTE_SRC,
      pts.length > 0, (el) => strip(el, pts, o)],
    ['gpu', 'GPU busy (%)', 'The GPU busy percentage from the box, averaged per slot (line) with the busiest moment (amber). Only while awake.',
      has(pts, 'gpu'), (el) => lineChart(el, [{ name: 'average', color: C[0], data: col(pts, 'gpu') },
        { name: 'peak', color: C[3], data: col(pts, 'gpu_max') }], Object.assign({ unit: '%', ymax: 100, ymin: 0, area: true }, o))],
    ['cpu', 'CPU busy (%)', 'Processor use from the box, averaged per slot. Kept for 7 days only. Only while awake.',
      has(pts, 'cpu'), (el) => lineChart(el, [{ name: 'CPU', color: C[1], data: col(pts, 'cpu') }],
        Object.assign({ unit: '%', ymax: 100, ymin: 0, area: true }, o))],
    ['load', 'CPU load', 'The 1-minute load average the idle rule uses: 1.0 means one core fully busy. Average per slot, with the peak in amber.',
      has(pts, 'load'), (el) => lineChart(el, [{ name: 'average', color: C[1], dec: 2, data: col(pts, 'load') },
        { name: 'peak', color: C[3], dec: 2, data: col(pts, 'load_max') }], Object.assign({ unit: 'load', ymin: 0, area: true }, o))],
    ['power', 'Power draw (W)', 'GPU power from the box (green) and the whole machine at the wall as read by the UPS (violet), averaged per slot.',
      has(pts, 'power') || has(pts, 'wall'), (el) => lineChart(el, [{ name: 'GPU', color: C[2], data: col(pts, 'power') },
        { name: 'wall', color: C[1], data: col(pts, 'wall') }], Object.assign({ unit: 'W', ymin: 0 }, o))],
    ['temp', 'GPU temperature (°C)', 'The GPU hot-spot temperature from the box: the highest value in each slot.',
      has(pts, 'temp'), (el) => lineChart(el, [{ name: 'GPU', color: C[4], data: col(pts, 'temp') }],
        Object.assign({ unit: '°C', ymin: 0 }, o))],
    ['mem', 'Memory and VRAM (GB)', 'RAM in use (blue) and video memory in use (violet), averaged per slot. Kept for 7 days only.',
      has(pts, 'mem') || has(pts, 'vram'), (el) => lineChart(el, [{ name: 'memory', color: C[0], dec: 1, data: col(pts, 'mem') },
        { name: 'VRAM', color: C[1], dec: 1, data: col(pts, 'vram', (v) => v / 1024) }], Object.assign({ unit: 'GB', ymin: 0 }, o))],
    ['leases', 'Who had it', 'One row per caller, a bar for each lease from the moment the box was ready until it was released or ended.',
      u && u.spans.length > 0, (el) => timeline(el, u.spans, u.callers, o)],
    ['hours', 'Hours used per caller', 'Time each caller held a lease on a ready box in this range. Overlapping leases each count, so the total can exceed the awake time.',
      u && u.callers.length > 0, (el) => hoursBars(el, u.callers)],
    ['days', 'Hours per day', 'Awake hours from the checks (green) and lease hours (blue), per calendar day in the broker\'s time zone.',
      u && u.days.some((x) => x.awake_h || x.lease_h), (el) => dayBars(el, u.days, [{ name: 'awake h', color: C[2], key: 'awake_h', dec: 1 },
        { name: 'in use h', color: C[0], key: 'lease_h', dec: 1 }], Object.assign({}, o, { unit: 'h', from: u.days[0].start, to: u.days[u.days.length - 1].start + 86400 }))],
    ['wakes', 'Wakes and sleeps per day', 'Counted from the checks: a wake is asleep then awake, a sleep is awake then asleep.',
      u && u.days.some((x) => x.wakes || x.sleeps), (el) => dayBars(el, u.days, [{ name: 'wakes', color: C[0], key: 'wakes' },
        { name: 'sleeps', color: C[3], key: 'sleeps' }], Object.assign({}, o, { unit: '', from: u.days[0].start, to: u.days[u.days.length - 1].start + 86400 }))],
  ];
}

export function create(ctx) {
  let range = '24h', data = null, focus = '', timer = 0;
  try { range = localStorage.getItem('w7900.range') || '24h'; } catch (e) { /* storage may be blocked */ }
  const chips = h('div', { class: 'chips' });
  const list = h('div', { class: 'grid two' });
  const el = h('div', null, chips, list);

  function drawChips() {
    chips.replaceChildren(...RANGES.map(([k, label]) => h('button', { class: 'chip', 'aria-pressed': String(k === range), text: label,
      onclick: () => { range = k; try { localStorage.setItem('w7900.range', k); } catch (e) { /* ignore */ } drawChips(); load(); } })));
  }
  async function load() {
    const [a, b] = await Promise.all([get('history?range=' + range), get('usage?range=' + range)]);
    const now = ctx.now();
    data = { points: a.ok ? a.data.points : [], step: a.ok ? a.data.step_s : 60, usage: b.ok ? b.data : null,
      o: { from: now - SECS[range], to: now, tz: ctx.tz, step: a.ok ? a.data.step_s : 60 } };
    draw();
  }
  function draw() {
    if (!data) return;
    const figs = figures(Object.assign({ points: data.points, usage: data.usage }), data.o).filter((f) => f[3]);
    if (!figs.length) { list.replaceChildren(h('div', { class: 'card empty wide', text: 'No history yet. It builds up as the broker runs.' })); return; }
    const hosts = [];
    list.replaceChildren(...figs.map(([id, title, note, , drawFn]) => {
      const host = h('div'), noteEl = h('div', { class: 'note', hidden: true, text: note });
      hosts.push(() => drawFn(host));
      const wide = ['awake', 'leases'].includes(id) ? ' wide' : '';
      return h('div', { class: 'card fig' + wide + (id === focus ? ' focus' : ''), id: 'fig-' + id },
        h('div', { class: 'card-head' }, h('h2', { class: 'card-title', text: title }),
          h('button', { class: 'info', 'aria-label': 'How is this worked out?', text: 'ⓘ', onclick: () => { noteEl.hidden = !noteEl.hidden; } })),
        noteEl, host);
    }));
    hosts.forEach((fn) => fn());
    if (focus) {
      const t = document.getElementById('fig-' + focus);
      if (t) t.scrollIntoView({ block: 'start' });
      focus = '';
    }
  }
  window.addEventListener('resize', () => { clearTimeout(timer); timer = setTimeout(() => { if (el.isConnected) draw(); }, 200); });
  drawChips();
  return { el, show: (arg) => { focus = arg === 'vram' ? 'mem' : arg === 'cpu' && data && !data.points.some((p) => p.cpu != null) ? 'load' : arg || ''; load(); } };
}
