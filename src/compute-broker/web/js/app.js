/** Shell: tabs, hash routing (#now, #history/gpu), 5 s status polling, the live pill. */
import { get } from './api.js';
import { h } from './ui.js';
import * as now from './now.js';
import * as cal from './cal.js';
import * as hist from './hist.js';
import * as log from './log.js';

const TABS = [
  ['now', 'Now', now, 'M12 3v9m5.5-6.2a8 8 0 1 1-11 0'],
  ['calendar', 'Calendar', cal, 'M4 6h16v14H4zM4 10h16M8 3v4m8-4v4'],
  ['history', 'History', hist, 'M4 20V10m6 10V4m6 16v-7m4 7H3'],
  ['log', 'Log', log, 'M5 6h14M5 12h14M5 18h9'],
];
const ctx = { status: null, tz: 'Asia/Kolkata', skew: 0, tab: 'now', arg: '', go };
const root = document.getElementById('root');
const tabs = document.getElementById('tabs');
const pill = h('span', { class: 'livepill wait' }, h('i'), h('span', { text: 'connecting' }));
const views = {};
let failures = 0;

/** Server time now, corrected for the phone's clock being off. */
ctx.now = () => Date.now() / 1000 + ctx.skew;

function go(tab, arg = '') {
  ctx.tab = tab; ctx.arg = arg;
  history.replaceState(null, '', '#' + tab + (arg ? '/' + arg : ''));
  render();
}

function render() {
  root.replaceChildren(h('div', { class: 'hdr' }, h('h1', { text: 'W7900' }), pill));
  for (const [id, label, mod] of TABS) {
    views[id] = views[id] || mod.create(ctx);
    if (id === ctx.tab) { root.append(views[id].el); views[id].show(ctx.arg); }
  }
  for (const b of tabs.children) b.setAttribute('aria-selected', String(b.dataset.tab === ctx.tab));
  window.scrollTo(0, 0);
}

function setPill(kind, text) {
  pill.className = 'livepill ' + kind;
  pill.lastChild.textContent = text;
}

async function poll() {
  const r = await get('status');
  if (r.ok && r.data) {
    failures = 0;
    ctx.status = r.data;
    ctx.tz = r.data.tz || ctx.tz;
    ctx.skew = r.data.now - Date.now() / 1000;
    const st = r.data.box && r.data.box.box;
    document.body.dataset.state = st === 'awake' ? 'awake' : st === 'hibernated' ? 'asleep' : 'warn';
    setPill(r.data.hub_fresh ? '' : 'wait', r.data.hub_fresh ? 'live' : 'numbers stale');
    if (views[ctx.tab] && views[ctx.tab].update) views[ctx.tab].update(r.data);
  } else if (++failures >= 2) {
    setPill('off', 'offline');
  }
}

function boot() {
  for (const [id, label, , path] of TABS) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    p.setAttribute('d', path); svg.append(p);
    tabs.append(h('button', { 'data-tab': id, role: 'tab', onclick: () => go(id) }, svg, h('span', { text: label })));
  }
  const [t, a] = location.hash.slice(1).split('/');
  if (TABS.some((x) => x[0] === t)) { ctx.tab = t; ctx.arg = a || ''; }
  render();
  poll();
  setInterval(() => { if (!document.hidden) poll(); }, 5000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
}
ctx.refresh = poll;
boot();
