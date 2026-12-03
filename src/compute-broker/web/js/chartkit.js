/** Shared chart pieces (hand-written SVG): sizing, nice y ticks, local-time x ticks, the tap/hover readout. */
import { svg, h } from './ui.js';
import { zoned, toEpoch, pad, DAY, MON } from './fmt.js';

export const M = { l: 40, r: 10, t: 10, b: 24 };

/** Make the svg for `host`, sized to the host's width. Returns {s, w, hgt, iw, ih}. */
export function frame(host, hgt, m = M) {
  const w = Math.max(240, host.clientWidth || 340);
  const s = svg('svg', { viewBox: '0 0 ' + w + ' ' + hgt, width: w, height: hgt, role: 'img', class: 'chart' });
  return { s, w, hgt, iw: w - m.l - m.r, ih: hgt - m.t - m.b, m };
}

/** ~4 round tick values from 0..max (or lo..hi). */
export function niceTicks(lo, hi, n = 4) {
  if (!(hi > lo)) hi = lo + 1;
  const raw = (hi - lo) / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw);
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(+v.toFixed(6));
  return out;
}

/** Local-time x ticks across [a, b]: [{t, label}], at most ~6. */
export function timeTicks(a, b, tz) {
  const short = b - a <= 36 * 3600;
  const z = zoned(a, tz), cands = [];
  const d0 = Date.UTC(z.y, z.m - 1, z.d) / 86400000;
  for (let d = d0; d <= d0 + (b - a) / 86400 + 1; d++) {
    const dt = new Date(d * 86400000);
    for (const hh of short ? [0, 6, 12, 18] : [0]) {
      const t = toEpoch(dt.getUTCFullYear(), dt.getUTCMonth() + 1, dt.getUTCDate(), hh, 0, tz);
      if (t >= a && t <= b) cands.push(t);
    }
  }
  const k = Math.ceil(cands.length / 6);
  return cands.filter((_, i) => i % k === 0).map((t) => ({ t, label: tickLabel(t, tz, short, b - a) }));
}

function tickLabel(t, tz, short, span) {
  const z = zoned(t, tz);
  if (short) return z.hh === 0 ? DAY[z.wd] : pad(z.hh) + ':00';
  return span <= 8 * 86400 ? DAY[z.wd] + ' ' + z.d : z.d + ' ' + MON[z.m - 1];
}

/** Full time label for the readout: "Tue 3 Dec 14:05". */
export function stamp(t, tz) {
  const z = zoned(t, tz);
  return DAY[z.wd] + ' ' + z.d + ' ' + MON[z.m - 1] + ' ' + pad(z.hh) + ':' + pad(z.mm);
}

/** Axis lines, y labels (the top one carries the unit) and x labels. */
export function axes(f, a, b, tz, ticks, unit, yOf) {
  const g = svg('g');
  for (const v of ticks) {
    const y = yOf(v);
    g.append(svg('line', { x1: f.m.l, x2: f.w - f.m.r, y1: y, y2: y, stroke: 'var(--grid)' }),
      svg('text', { x: f.m.l - 6, y: y + 4, 'text-anchor': 'end', fill: 'var(--graphite-2)', 'font-size': 11 },
        String(v) + (v === ticks[ticks.length - 1] && unit ? ' ' + unit : '')));
  }
  for (const k of timeTicks(a, b, tz)) {
    const x = f.m.l + (k.t - a) / (b - a) * f.iw;
    g.append(svg('line', { x1: x, x2: x, y1: f.m.t, y2: f.hgt - f.m.b, stroke: 'var(--grid)' }),
      svg('text', { x, y: f.hgt - 6, 'text-anchor': 'middle', fill: 'var(--graphite-2)', 'font-size': 11 }, k.label));
  }
  return g;
}

/** Wire tap / hover: find(xFraction) -> {x, text, dots?: [[x, y, color]]} or null. Text goes to `readout`. */
export function readout(f, readoutEl, find, idle) {
  const cursor = svg('g'); f.s.append(cursor);
  const move = (ev) => {
    const r = f.s.getBoundingClientRect();
    const px = (ev.clientX - r.left) * (f.w / r.width) - f.m.l;
    const hit = find(Math.max(0, Math.min(1, px / f.iw)));
    cursor.replaceChildren();
    if (!hit) { readoutEl.textContent = idle; return; }
    cursor.append(svg('line', { x1: hit.x, x2: hit.x, y1: f.m.t, y2: f.hgt - f.m.b, stroke: 'var(--pearl-2)', 'stroke-dasharray': '3 3' }),
      ...(hit.dots || []).map(([x, y, c]) => svg('circle', { cx: x, cy: y, r: 4, fill: c, stroke: '#000' })));
    readoutEl.textContent = hit.text;
  };
  f.s.addEventListener('pointermove', move);
  f.s.addEventListener('pointerdown', move);
  f.s.style.touchAction = 'pan-y';
}

/** Index of the item in sorted `xs` nearest to `x`. */
export function nearest(xs, x) {
  let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (xs[mid] < x) lo = mid; else hi = mid; }
  return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
}

/** A small legend: swatch plus name, so colour is never the only cue. */
export function legend(items) {
  return h('div', { class: 'legend' }, items.map(([name, color]) => h('span', null, h('i', { style: { background: color } }), name)));
}
