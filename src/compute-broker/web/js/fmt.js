/** Number and time formatting. Times are shown in the broker's zone (ctx.tz), not the phone's. */
export const pad = (n) => String(n).padStart(2, '0');
export const num = (x, d = 0) => (typeof x === 'number' && isFinite(x) ? x.toFixed(d) : '-');

/** "2 h 05 min", "35 min", "40 s". */
export function dur(sec) {
  sec = Math.max(0, Math.round(sec));
  if (sec < 90) return sec + ' s';
  const m = Math.round(sec / 60);
  if (m < 60) return m + ' min';
  const h = Math.floor(m / 60);
  return h >= 48 ? Math.round(h / 24) + ' days' : h + ' h ' + pad(m % 60) + ' min';
}

const cache = {};
function parts(ts, tz, opts) {
  const key = tz + JSON.stringify(opts);
  cache[key] = cache[key] || new Intl.DateTimeFormat('en-GB', Object.assign({ timeZone: tz }, opts));
  const out = {};
  for (const p of cache[key].formatToParts(new Date(ts * 1000))) out[p.type] = p.value;
  return out;
}
/** {y, m, d, hh, mm, wd (0 = Monday)} of an epoch in a zone. */
export function zoned(ts, tz) {
  const p = parts(ts, tz, { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
    weekday: 'short', hourCycle: 'h23' });
  const wd = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].indexOf(p.weekday);
  return { y: +p.year, m: +p.month, d: +p.day, hh: +p.hour, mm: +p.minute, wd };
}
export const hhmm = (ts, tz) => { const z = zoned(ts, tz); return pad(z.hh) + ':' + pad(z.mm); };
export const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export const DAY = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
export const dayLabel = (ts, tz) => { const z = zoned(ts, tz); return DAY[z.wd] + ' ' + z.d + ' ' + MON[z.m - 1]; };
/** "Today 14:05", "Yesterday 09:00", else "Mon 2 Dec 09:00". */
export function when(ts, tz, now) {
  const a = zoned(ts, tz), b = zoned(now, tz);
  const days = Math.round((Date.UTC(b.y, b.m - 1, b.d) - Date.UTC(a.y, a.m - 1, a.d)) / 86400000);
  const t = pad(a.hh) + ':' + pad(a.mm);
  return (days === 0 ? 'Today' : days === 1 ? 'Yesterday' : dayLabel(ts, tz)) + ' ' + t;
}
/** Epoch of a wall-clock time in a zone (two passes handle DST). */
export function toEpoch(y, mo, d, hh, mm, tz) {
  let guess = Date.UTC(y, mo - 1, d, hh, mm) / 1000;
  for (let i = 0; i < 2; i++) {
    const z = zoned(guess, tz);
    guess += (Date.UTC(y, mo - 1, d, hh, mm) - Date.UTC(z.y, z.m - 1, z.d, z.hh, z.mm)) / 1000;
  }
  return guess;
}
