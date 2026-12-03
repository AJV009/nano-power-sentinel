/** Line / area chart and the awake-vs-asleep strip. Data in, SVG out, readout on tap. */
import { svg, h } from './ui.js';
import { frame, niceTicks, axes, readout, nearest, stamp } from './chartkit.js';

/** series: [{name, color, unit?, data: [[t, v|null]], dec?}]. opts: from, to, step, unit, ymin, ymax, area. */
export function lineChart(host, series, o) {
  const f = frame(host, 180);
  const all = series.flatMap((s) => s.data.map((p) => p[1]).filter((v) => v != null));
  const hi = o.ymax != null ? o.ymax : Math.max(1, ...all) * 1.08;
  const lo = o.ymin != null ? o.ymin : Math.min(0, ...all);
  const ticks = niceTicks(lo, hi, 4);
  const top = ticks[ticks.length - 1] > hi ? ticks[ticks.length - 1] : hi;
  const xOf = (t) => f.m.l + (t - o.from) / (o.to - o.from) * f.iw;
  const yOf = (v) => f.m.t + f.ih - (v - lo) / (top - lo) * f.ih;
  f.s.append(axes(f, o.from, o.to, o.tz, ticks, o.unit, yOf));
  series.forEach((s, i) => {
    let d = '', area = '', prev = null, run = [];
    const flush = () => {
      if (run.length > 1 && o.area && i === 0) area += 'M' + run[0][0] + ' ' + yOf(lo) + 'L' + run.map((p) => p.join(' ')).join('L') +
        'L' + run[run.length - 1][0] + ' ' + yOf(lo) + 'Z';
      run = [];
    };
    for (const [t, v] of s.data) {
      if (v == null) { prev = null; flush(); continue; }
      if (prev != null && t - prev > o.step * 3.5) { prev = null; flush(); }   // a gap breaks the line
      const p = [+xOf(t).toFixed(1), +yOf(v).toFixed(1)];
      d += (prev == null ? 'M' : 'L') + p.join(' ');
      run.push(p); prev = t;
    }
    flush();
    if (area) f.s.append(svg('path', { d: area, fill: s.color, opacity: 0.16 }));
    f.s.append(svg('path', { d: d.trim(), fill: 'none', stroke: s.color, 'stroke-width': 2, 'stroke-linejoin': 'round' }));
    if (s.data.filter((p) => p[1] != null).length === 1) {  // a lone point would be invisible as a path
      const p = s.data.find((q) => q[1] != null);
      f.s.append(svg('circle', { cx: xOf(p[0]), cy: yOf(p[1]), r: 3, fill: s.color }));
    }
  });
  const ts = series[0].data.map((p) => p[0]);
  const idle = 'Tap the graph for exact values';
  const out = h('div', { class: 'readout', text: idle });
  readout(f, out, (frac) => {
    const t = o.from + frac * (o.to - o.from), i = nearest(ts, t);
    if (Math.abs(ts[i] - t) > Math.max(o.step * 4, (o.to - o.from) / 40)) return null;
    const dots = [], parts = [];
    for (const s of series) {
      const p = s.data[nearest(s.data.map((q) => q[0]), ts[i])];
      if (p && p[1] != null && Math.abs(p[0] - ts[i]) <= o.step) {
        dots.push([xOf(p[0]), yOf(p[1]), s.color]);
        parts.push(s.name + ' ' + p[1].toFixed(s.dec == null ? 0 : s.dec) + ' ' + (s.unit || o.unit || ''));
      }
    }
    return { x: xOf(ts[i]), text: stamp(ts[i], o.tz) + ' · ' + (parts.join(', ') || 'no data'), dots };
  }, idle);
  host.replaceChildren(out, f.s);
}

/** Awake (green, brighter = more of the bucket awake) over a dark asleep track. pts: [{ts, awake}]. */
export function strip(host, pts, o) {
  const f = frame(host, 74);
  const xOf = (t) => f.m.l + (t - o.from) / (o.to - o.from) * f.iw;
  const y0 = f.m.t + 6, hh = 30;
  f.s.append(svg('rect', { x: f.m.l, y: y0, width: f.iw, height: hh, rx: 6, fill: 'var(--s3)' }));
  for (const p of pts) {
    if (p.awake == null || p.awake <= 0) continue;
    const x = xOf(p.ts), w = Math.max(1.5, xOf(p.ts + o.step) - x);
    f.s.append(svg('rect', { x, y: y0, width: w, height: hh, fill: 'var(--ok)', opacity: 0.25 + 0.75 * p.awake }));
  }
  f.s.append(axes(f, o.from, o.to, o.tz, [], '', () => 0));
  const ts = pts.map((p) => p.ts), idle = 'Green = awake, dark = asleep. Tap for a time.';
  const out = h('div', { class: 'readout', text: idle });
  readout(f, out, (frac) => {
    const t = o.from + frac * (o.to - o.from);
    const i = ts.length ? nearest(ts, t) : -1;
    const near = i >= 0 && Math.abs(ts[i] - t) <= o.step * 1.5 && pts[i].awake != null;
    const v = near ? pts[i].awake : 0;
    return { x: xOf(t), text: stamp(t, o.tz) + ' · ' + (!near ? 'asleep or no data' : v >= 0.99 ? 'awake' :
      v <= 0 ? 'asleep' : 'awake ' + Math.round(v * 100) + '% of the time') };
  }, idle);
  host.replaceChildren(out, f.s);
}
