/** Wake now / Keep awake / Sleep now: the owner's three buttons and their sheets. */
import { h, sheet, toast, act } from './ui.js';
import { post, errText } from './api.js';

const LENGTHS = [[60, '1 h'], [240, '4 h'], [480, '8 h']];

function lengthSheet(ctx, title, what, done) {
  sheet(title, (close) => {
    return h('div', { class: 'stack' },
      h('div', { class: 'row-btns' }, LENGTHS.map(([min, label]) => h('button', {
        class: 'pill-btn primary', style: { flex: '1' }, text: label, onclick: async (e) => {
          const r = await act(e.currentTarget, () => post('box/wake', { minutes: min, what }));
          if (!r.ok) return toast(errText(r), 'bad');
          close(); toast(done + ' for ' + label); ctx.refresh();
        } }))));
  });
}

function sleepSheet(ctx) {
  sheet('Put the W7900 to sleep?', (close) => {
    const note = h('div', { class: 'err' });
    const list = h('div', { class: 'stack' });
    async function go(force, btn) {
      const r = await act(btn, () => post('box/sleep', { confirm: true, force }));
      if (r.ok) { close(); toast('Sleeping'); return ctx.refresh(); }
      if (r.data && r.data.code === 'leases_active') {
        note.textContent = r.data.error + '. Sleeping now cuts them off.';
        list.replaceChildren(...r.data.leases.map((l) => h('div', { class: 'muted', text: l.who + ' · ' + (l.what || l.state) })),
          h('button', { class: 'pill-btn btn-danger', text: 'Sleep anyway', onclick: (e) => go(true, e.currentTarget) }));
      } else note.textContent = errText(r);
    }
    return [h('p', { class: 'muted', text: 'It wakes again when someone asks for it.' }), note, list,
      h('button', { class: 'pill-btn primary', text: 'Sleep now', onclick: (e) => go(false, e.currentTarget) })];
  });
}

/** The button grid; which buttons show depends on the box state. */
export function controls(ctx, st) {
  const awake = st.box && st.box.box === 'awake';
  const kids = [];
  if (!awake) kids.push(h('button', { class: 'pill-btn primary span2', text: 'Wake now',
    onclick: () => lengthSheet(ctx, 'Wake the W7900 for how long?', 'wake from the dashboard', 'Waking') }));
  else kids.push(
    h('button', { class: 'pill-btn', text: 'Keep awake',
      onclick: () => lengthSheet(ctx, 'Keep it awake for how long?', 'keep awake from the dashboard', 'Keeping it awake') }),
    h('button', { class: 'pill-btn btn-danger', text: 'Sleep now', onclick: () => sleepSheet(ctx) }));
  return h('div', { class: 'ctrls' }, kids);
}
