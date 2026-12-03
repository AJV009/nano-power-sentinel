/** Calendar screen: a week as a time grid, Saturdays shaded, tap a booking for details and Cancel. */
import { h, sheet, toast, act, fill } from './ui.js';
import { get, del, errText } from './api.js';
import { zoned, toEpoch, hhmm, dayLabel, dur, DAY, MON } from './fmt.js';
import { openForm } from './calform.js';

const H = 624, DAYS = 7;

/** Start-of-day epochs for the 7 days of the week `off` weeks from now (Monday first). */
function weekDays(ctx, off) {
  const z = zoned(ctx.now(), ctx.tz);
  const base = Date.UTC(z.y, z.m - 1, z.d) / 86400000 - z.wd + off * 7;
  return Array.from({ length: DAYS }, (_, i) => {
    const d = new Date((base + i) * 86400000);
    return toEpoch(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate(), 0, 0, ctx.tz);
  });
}

function details(ctx, b, reload) {
  sheet(b.what || 'Booking', (close) => {
    const kv = (k, v) => h('div', { class: 'kv' }, h('span', { text: k }), h('span', { text: v }));
    const series = b.repeat ? ' (' + b.repeat + ')' : '';
    return h('div', null,
      kv('Who', b.who), kv('When', dayLabel(b.start, ctx.tz) + ' ' + hhmm(b.start, ctx.tz) + ' to ' + hhmm(b.end, ctx.tz)),
      kv('Length', dur(b.end - b.start)), kv('Priority', b.priority + (b.exclusive ? ', exclusive' : '')),
      b.repeat ? kv('Repeats', b.repeat) : null,
      kv('State', b.state + (b.reason ? ' (' + b.reason + ')' : '')),
      h('div', { class: 'row-btns', style: { marginTop: '16px' } },
        // b.id: a fired occurrence of a series is its own row; cancelling it must not cancel the series
        ['booked', 'active'].includes(b.state) ? h('button', { class: 'pill-btn btn-danger',
          text: b.repeat ? 'Cancel the whole series' : 'Cancel booking',
          onclick: async (e) => {
            const r = await act(e.currentTarget, () => del('bookings/' + b.id));
            if (!r.ok) return toast(errText(r), 'bad');
            close(); toast('Cancelled' + series); reload();
          } }) : null,
        h('button', { class: 'pill-btn', text: 'Close', onclick: close })));
  });
}

function column(ctx, d0, data, reload) {
  const d1 = d0 + 86400;
  const sat = zoned(d0 + 7200, ctx.tz).wd === 5;
  const col = h('div', { class: 'col' + (sat ? ' sat' : '') });
  if (sat) col.append(h('div', { class: 'satnote', text: 'no bookings: power cut day' }));
  for (const b of data) {
    if (b.end <= d0 || b.start >= d1) continue;
    const top = (Math.max(b.start, d0) - d0) / 86400 * H, bot = (Math.min(b.end, d1) - d0) / 86400 * H;
    col.append(h('button', { class: 'blk ' + b.priority + (b.exclusive ? ' excl' : ''), 'aria-label': b.who + ' ' + hhmm(b.start, ctx.tz),
      style: { top: top + 'px', height: Math.max(18, bot - top - 1) + 'px' }, onclick: () => details(ctx, b, reload) },
      hhmm(b.start, ctx.tz) + ' ' + b.who));
  }
  const n = ctx.now();
  if (n >= d0 && n < d1) col.append(h('div', { class: 'nowline', style: { top: (n - d0) / 86400 * H + 'px' } }));
  return col;
}

export function create(ctx) {
  let off = 0, data = [], missing = false;
  const body = h('div', { class: 'card' });
  const fab = h('button', { class: 'fab', text: '+ Book', onclick: () => openForm(ctx, reload) });
  const el = h('div', null, body, fab);
  async function reload() {
    const days = weekDays(ctx, off);
    const r = await get('bookings?from=' + days[0] + '&to=' + (days[6] + 86400));
    missing = r.status === 404;
    data = r.ok && r.data ? r.data.bookings || [] : [];
    draw();
  }
  function draw() {
    const days = weekDays(ctx, off);
    const z0 = zoned(days[0] + 7200, ctx.tz), z6 = zoned(days[6] + 7200, ctx.tz);
    const title = z0.d + ' ' + MON[z0.m - 1] + ' to ' + z6.d + ' ' + MON[z6.m - 1];
    const hours = h('div', { class: 'hours' }, [0, 3, 6, 9, 12, 15, 18, 21].map((hh) => h('span',
      { style: { top: hh / 24 * H + 'px' }, text: String(hh).padStart(2, '0') })));
    const head = [h('div')].concat(days.map((d0, i) => {
      const z = zoned(d0 + 7200, ctx.tz);
      const today = ctx.now() >= d0 && ctx.now() < d0 + 86400;
      return h('div', { class: 'dh' + (today ? ' today' : '') + (z.wd === 5 ? ' sat' : '') }, DAY[z.wd], h('b', { text: z.d }));
    }));
    fab.hidden = missing;
    fill(body,
      h('div', { class: 'weeknav' },
        h('button', { 'aria-label': 'Previous week', text: '‹', onclick: () => { off--; reload(); } }),
        h('button', { class: 'title', style: { flex: '1' }, text: off === 0 ? 'This week · ' + title : title, onclick: () => { off = 0; reload(); } }),
        h('button', { 'aria-label': 'Next week', text: '›', onclick: () => { off++; reload(); } })),
      missing ? h('div', { class: 'empty', text: 'Bookings are not switched on yet' }) : null,
      h('div', { class: 'wk' }, head, hours, days.map((d0) => column(ctx, d0, data, reload))),
      h('div', { class: 'legend' }, h('span', null, h('i', { style: { background: 'var(--c3)' } }), 'owner'),
        h('span', null, h('i', { style: { background: 'var(--c1)' } }), 'high'),
        h('span', null, h('i', { style: { background: 'var(--c2)' } }), 'normal'),
        h('span', null, h('i', { style: { background: 'var(--graphite-2)' } }), 'low'),
        h('span', { style: { color: 'var(--amber)' } }, 'Saturday: power cut, no bookings')));
  }
  return { el, show: () => { reload(); } };
}
