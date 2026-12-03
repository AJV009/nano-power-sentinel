/** Bar-style figures: lease timeline rows, hours per caller, per-day grouped bars. */
import { svg, h } from './ui.js';
import { frame, niceTicks, axes, readout, legend, stamp } from './chartkit.js';
import { dur, dayLabel } from './fmt.js';

export const PALETTE = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)', 'var(--c6)'];

/** One row per caller (top 5 by hours, the rest as "others"), a bar per lease span. */
export function timeline(host, spans, callers, o) {
  const names = callers.slice(0, 5).map((c) => c.who);
  const rows = names.concat(callers.length > 5 ? ['others'] : []);
  const rowH = 26, m = { l: 96, r: 10, t: 6, b: 24 };
  const f = frame(host, m.t + m.b + rows.length * rowH, m);
  const xOf = (t) => m.l + (t - o.from) / (o.to - o.from) * f.iw;
  f.s.append(axes(f, o.from, o.to, o.tz, [], '', () => 0));
  rows.forEach((name, i) => {
    f.s.append(svg('text', { x: m.l - 8, y: m.t + i * rowH + 17, 'text-anchor': 'end', fill: 'var(--pearl-2)', 'font-size': 11 },
      name.length > 13 ? name.slice(0, 12) + '…' : name));
  });
  const bars = spans.map((s) => {
    const i = names.indexOf(s.who), row = i < 0 ? rows.length - 1 : i;
    const x = xOf(s.start), w = Math.max(3, xOf(s.end) - x);
    f.s.append(svg('rect', { x, y: m.t + row * rowH + 3, width: w, height: rowH - 8, rx: 3, fill: PALETTE[row % 6] }));
    return { s, x, w, y: m.t + row * rowH + 3 };
  });
  const idle = 'Tap a bar for who, why and how long';
  const out = h('div', { class: 'readout', text: idle });
  readout(f, out, (frac) => {
    const px = m.l + frac * f.iw;
    const hit = bars.find((b) => px >= b.x - 2 && px <= b.x + b.w + 2);
    if (!hit) return null;
    const s = hit.s;
    return { x: px, text: s.who + ' · ' + (s.what || 'no reason') + ' · ' + stamp(s.start, o.tz) + ' for ' + dur(s.end - s.start) };
  }, idle);
  host.replaceChildren(out, f.s);
}

/** Horizontal bars: hours per caller, biggest first. Each bar is a labelled row. */
export function hoursBars(host, callers) {
  const max = Math.max(0.01, ...callers.map((c) => c.hours));
  host.replaceChildren(...callers.slice(0, 8).map((c, i) => h('div', { class: 'hb' },
    h('span', { class: 'hb-name', text: c.who }),
    h('span', { class: 'hb-track' }, h('i', { style: { width: Math.max(2, c.hours / max * 100) + '%', background: PALETTE[i % 6] } })),
    h('span', { class: 'hb-val', text: c.hours.toFixed(1) + ' h' }))));
}

/** Grouped bars per local day. groups: [{name, color, key, dec?, unit}]. */
export function dayBars(host, days, groups, o) {
  const f = frame(host, 170);
  const hi = Math.max(1, ...days.flatMap((d) => groups.map((g) => d[g.key] || 0)));
  const ticks = niceTicks(0, hi, 4), top = Math.max(hi, ticks[ticks.length - 1]);
  const yOf = (v) => f.m.t + f.ih - v / top * f.ih;
  const slot = f.iw / days.length, bw = Math.max(1.5, Math.min(14, slot / groups.length - 1));
  const to = o.to, from = o.from;
  f.s.append(axes(f, from, to, o.tz, ticks, o.unit || '', yOf));
  days.forEach((d, i) => groups.forEach((g, j) => {
    const v = d[g.key] || 0;
    if (v <= 0) return;
    const x = f.m.l + i * slot + (slot - bw * groups.length) / 2 + j * bw;
    f.s.append(svg('rect', { x, y: yOf(v), width: bw, height: Math.max(1, yOf(0) - yOf(v)), fill: g.color, rx: 1.5 }));
  }));
  const idle = 'Tap a day for its numbers';
  const out = h('div', { class: 'readout', text: idle });
  readout(f, out, (frac) => {
    const i = Math.min(days.length - 1, Math.floor(frac * days.length)), d = days[i];
    return { x: f.m.l + (i + 0.5) * slot, text: dayLabel(d.start + 7200, o.tz) + ' · ' +
      groups.map((g) => (g.dec ? (d[g.key] || 0).toFixed(g.dec) : d[g.key] || 0) + ' ' + g.name).join(', ') };
  }, idle);
  host.replaceChildren(out, f.s, legend(groups.map((g) => [g.name, g.color])));
}
