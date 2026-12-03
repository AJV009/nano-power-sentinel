/** Now screen: the box in plain words, live numbers, leases, idle switch, controls. */
import { h } from './ui.js';
import { num } from './fmt.js';
import { controls } from './controls.js';
import { leaseCard } from './leases.js';
import { idleCard } from './idle.js';

const STATE = { awake: 'Awake', hibernated: 'Asleep' };

function ups(u) {
  if (!u || !u.ok) return 'UPS not readable';
  return u.on_battery ? 'UPS on battery, ' + num(u.charge) + '%' : 'Mains power, UPS ' + num(u.charge) + '%';
}

function tile(ctx, key, label, value, unit, extra = {}) {
  return h('button', { class: 'tile' + (extra.hot ? ' hot' : ''), onclick: () => ctx.go('history', key),
    'aria-label': label + ' history' },
    h('div', { class: 'k', text: label }),
    h('div', { class: 'v' }, value, h('small', { text: unit })),
    extra.pct != null ? h('div', { class: 'bar', style: { width: Math.min(100, extra.pct) + '%' } }) : null);
}

function tiles(ctx, v) {
  if (!v) return h('div', { class: 'empty', text: 'No live numbers while the box is asleep' });
  const g = v.gpu || {}, c = v.cpu || {}, m = v.mem || {};
  const vramGb = g.vram_used_mb != null ? g.vram_used_mb / 1024 : null;
  const vramTot = g.vram_total_mb != null ? g.vram_total_mb / 1024 : null;
  // An unused card powers itself down: its sensors then read nothing and the agent reports 0 % busy.
  const resting = g.busy_pct == null && (v.activity || {}).gpu_busy_pct === 0;
  const busy = resting ? 0 : g.busy_pct;
  return h('div', { class: 'tiles' },
    tile(ctx, 'gpu', 'GPU busy', num(busy), '%', { pct: busy }),
    resting ? tile(ctx, 'power', 'GPU power', 'resting', '') : tile(ctx, 'power', 'GPU power', num(g.power_w), 'W'),
    resting ? tile(ctx, 'temp', 'GPU temp', 'resting', '')
      : tile(ctx, 'temp', 'GPU temp', num(g.temp_junction_c), '°C', { hot: g.temp_junction_c > 85 }),
    tile(ctx, 'cpu', 'CPU', num(c.util_pct), '%', { pct: c.util_pct }),
    tile(ctx, 'mem', 'Memory', num(m.used_gb, 1), 'of ' + num(m.total_gb) + ' GB',
      { pct: m.total_gb ? 100 * m.used_gb / m.total_gb : null }),
    tile(ctx, 'vram', 'VRAM', num(vramGb, 1), 'of ' + num(vramTot) + ' GB',
      { pct: vramTot ? 100 * vramGb / vramTot : null }));
}

export function create(ctx) {
  const hero = h('div', { class: 'card hero' });
  const live = h('div', { class: 'card' });
  const leases = h('div', { class: 'card' });
  const idle = h('div', { class: 'card' });
  const el = h('div', { class: 'grid two' }, hero, live, leases, idle);
  function update(st) {
    const box = (st.box && st.box.box) || 'unknown';
    hero.replaceChildren(
      h('div', { class: 'state', text: STATE[box] || (box === 'unknown' ? 'Not sure' : box) }),
      h('div', { class: 'sub' }, h('b', { text: ups(st.ups) }),
        st.box && st.box.error ? ' · the Jetson did not answer' : ''),
      controls(ctx, st));
    live.replaceChildren(h('div', { class: 'card-head' }, h('h2', { class: 'card-title', text: 'Live' })), tiles(ctx, st.vitals));
    leaseCard(ctx, leases, st);
    idleCard(ctx, idle, st);
  }
  return { el, show: () => ctx.status && update(ctx.status), update };
}
