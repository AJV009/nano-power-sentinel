/** Idle-sleep card: the on / test / off switch, the countdown and what is keeping the box awake. */
import { h, toast, fill } from './ui.js';
import { post, errText } from './api.js';

const MODES = [['on', 'On'], ['dry', 'Test only'], ['off', 'Off']];
const SHOW = 4;

function line(i) {
  if (i.mode === 'off') return 'Idle sleep is off: the box stays up until you sleep it.';
  if (i.minutes_left != null) return (i.mode === 'dry' ? 'Would sleep in ' : 'Sleeps in ') + i.minutes_left + ' min if nothing changes';
  return i.blockers && i.blockers.length ? 'Not sleeping, because:' : 'Checking…';
}

/** Fill the card from status.idle. */
export function idleCard(ctx, card, st) {
  const i = st.idle || {};
  const open = card.dataset.open === '1';
  const bl = i.blockers || [];
  const shown = open ? bl : bl.slice(0, SHOW);
  fill(card,
    h('div', { class: 'card-head' }, h('h2', { class: 'card-title', text: 'Sleep when idle' }),
      h('span', { class: 'pill', text: 'after ' + (i.window_min || '?') + ' min quiet' })),
    h('div', { class: 'seg', role: 'group', 'aria-label': 'Idle sleep mode' }, MODES.map(([m, label]) => h('button', {
      'aria-pressed': String(i.mode === m), text: label, onclick: async () => {
        const r = await post('idle', { mode: m });
        if (!r.ok) return toast(errText(r), 'bad');
        toast('Idle sleep: ' + label); ctx.refresh();
      } }))),
    h('div', { class: 'idle-line', text: line(i) }),
    bl.length && i.mode !== 'off' ? h('div', { class: 'blockers' }, shown.map((b) => h('span', { class: 'pill', text: b }))) : null,
    bl.length > SHOW ? h('button', { class: 'sub-btn', text: open ? 'Show less' : 'Show all ' + bl.length,
      onclick: () => { card.dataset.open = open ? '0' : '1'; idleCard(ctx, card, st); } }) : null);
}
