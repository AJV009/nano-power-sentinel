/** The add-booking sheet: when, how long, who, priority, repeat. A refusal shows the reason and a one-tap next free slot. */
import { h, sheet, toast, act } from './ui.js';
import { post, errText } from './api.js';
import { zoned, toEpoch, pad, dayLabel, hhmm } from './fmt.js';

const LEN = [[30, '30 min'], [60, '1 h'], [120, '2 h'], [240, '4 h'], [480, '8 h']];
const REASON = { saturday: 'Saturday is the power-cut day: nothing can be booked on it.', past: 'That time has already passed.',
  clash: 'That slot clashes with another booking.' };

const field = (label, input) => h('label', { class: 'field' }, label, input);
const sel = (opts, val) => {
  const s = h('select', null, opts.map(([v, t]) => h('option', { value: v, text: t })));
  s.value = val; return s;
};

/** Open the sheet; onDone() runs after a booking was saved. */
export function openForm(ctx, onDone) {
  const z = zoned(ctx.now() + 3600, ctx.tz);
  sheet('Book the W7900', (close) => {
    const date = h('input', { type: 'date', value: z.y + '-' + pad(z.m) + '-' + pad(z.d) });
    const time = h('input', { type: 'time', value: pad(z.hh) + ':00' });
    let minutes = 120;
    const lens = h('div', { class: 'chips' });
    const drawLens = () => lens.replaceChildren(...LEN.map(([m, t]) => h('button', { class: 'chip', 'aria-pressed': String(m === minutes),
      text: t, onclick: () => { minutes = m; drawLens(); } })));
    drawLens();
    const who = h('input', { type: 'text', value: 'owner', maxlength: '60' });
    const what = h('input', { type: 'text', placeholder: 'What for', maxlength: '120' });
    const prio = sel([['low', 'Low'], ['normal', 'Normal'], ['high', 'High'], ['owner', 'Owner']], 'normal');
    const rep = sel([['', 'Does not repeat'], ['daily', 'Every day'], ['weekdays', 'Mon to Fri'], ['weekly', 'Every week']], '');
    const excl = h('input', { type: 'checkbox' });
    const msg = h('div', { class: 'stack' });
    async function save(btn) {
      const [y, mo, d] = date.value.split('-').map(Number), [hh, mm] = time.value.split(':').map(Number);
      if (!y || isNaN(hh)) { msg.replaceChildren(h('div', { class: 'err', text: 'Pick a day and a time' })); return; }
      const body = { who: who.value || 'owner', what: what.value, start: toEpoch(y, mo, d, hh, mm, ctx.tz), minutes,
        priority: prio.value, repeat: rep.value, exclusive: excl.checked };
      const r = await act(btn, () => post('bookings', body));
      if (r.ok) { close(); toast('Booked'); return onDone(); }
      const nf = r.data && r.data.next_free;
      msg.replaceChildren(h('div', { class: 'err', text: REASON[r.data && r.data.code] || errText(r) }),
        nf ? h('button', { class: 'pill-btn', text: 'Next free: ' + dayLabel(nf, ctx.tz) + ' ' + hhmm(nf, ctx.tz), onclick: () => {
          const n = zoned(nf, ctx.tz);
          date.value = n.y + '-' + pad(n.m) + '-' + pad(n.d); time.value = pad(n.hh) + ':' + pad(n.mm); msg.replaceChildren();
        } }) : null);
    }
    return h('div', { class: 'stack' },
      h('div', { class: 'row-btns' }, h('div', { style: { flex: '1' } }, field('Day', date)), h('div', { style: { flex: '1' } }, field('Start', time))),
      h('div', null, h('div', { class: 'muted', text: 'How long' }), lens),
      field('For', what), field('Who', who), field('Priority', prio), field('Repeat', rep),
      h('label', { class: 'field inline' }, 'Nobody else can share the box', excl), msg,
      h('button', { class: 'pill-btn primary', text: 'Book it', style: { width: '100%' }, onclick: (e) => save(e.currentTarget) }));
  });
}
