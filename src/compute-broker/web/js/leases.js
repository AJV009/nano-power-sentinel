/** Active, queued and paused leases with Release, +1 h, Pin and Resume. */
import { h, toast, act } from './ui.js';
import { post, del, get, errText } from './api.js';
import { dur } from './fmt.js';

const WAIT = { waiting: 'Waiting for the box', waking: 'Waking the box', queued: 'Queued', paused: 'Paused' };
const PRIO = { owner: 'ok', high: 'acc', low: '' };

async function run(ctx, btn, fn, msg) {
  const r = await act(btn, fn);
  if (!r.ok) return toast(errText(r), 'bad');
  toast(msg); ctx.refresh();
}

function row(ctx, l) {
  const left = l.state === 'ready' ? dur(l.until - ctx.now()) + ' left' : WAIT[l.state] || l.state;
  const b = [];
  if (l.state === 'paused') b.push(h('button', { class: 'pill-btn primary', text: 'Resume',
    onclick: (e) => run(ctx, e.currentTarget, () => post('leases/' + l.id + '/resume'), 'Resumed') }));
  if (l.state === 'ready' || l.state === 'waking' || l.state === 'waiting') b.push(h('button', { class: 'pill-btn',
    text: '+1 h', onclick: (e) => run(ctx, e.currentTarget, () => post('leases/' + l.id + '/renew', { minutes: 60 }), 'Added an hour') }));
  if ('pinned' in l && l.state !== 'queued') b.push(h('button', { class: 'pill-btn', 'aria-pressed': String(!!l.pinned),
    text: l.pinned ? 'Pinned' : 'Pin', onclick: (e) => run(ctx, e.currentTarget,
      () => post('leases/' + l.id + '/pin', { pinned: !l.pinned }), l.pinned ? 'Unpinned' : 'Pinned: it will not be paused') }));
  b.push(h('button', { class: 'pill-btn', text: l.state === 'queued' ? 'Cancel' : 'Release',
    onclick: (e) => run(ctx, e.currentTarget, () => del('leases/' + l.id), 'Released') }));
  return h('div', { class: 'lease' },
    h('div', { class: 'top' }, h('span', { class: 'who', text: l.who }),
      h('span', { class: 'pill ' + (PRIO[l.priority] || ''), text: l.priority || 'normal' })),
    h('div', { class: 'what', text: l.what || '(no reason given)' }),
    h('div', { class: 'top', style: { marginBottom: '8px' } }, h('span', { class: 'left', text: left }),
      l.exclusive ? h('span', { class: 'pill', text: 'exclusive' }) : null),
    h('div', { class: 'row-btns' }, b));
}

/** Fill `card` from status leases merged with /queue (queued and paused ones), grouped. */
export async function leaseCard(ctx, card, st) {
  const q = await get('queue');
  const seen = new Map((st.leases || []).map((l) => [l.id, l]));
  if (q.ok && q.data) for (const l of [].concat(q.data.queued || [], q.data.paused || [])) if (!seen.has(l.id)) seen.set(l.id, l);
  const all = [...seen.values()];
  const groups = [['On the box', (l) => !['queued', 'paused'].includes(l.state)], ['Queued', (l) => l.state === 'queued'],
    ['Paused', (l) => l.state === 'paused']];
  const kids = [h('div', { class: 'card-head' }, h('h2', { class: 'card-title', text: 'Who is using it' }))];
  if (!all.length) kids.push(h('div', { class: 'empty', text: 'Nobody has asked for it' }));
  for (const [title, test] of groups) {
    const rows = all.filter(test);
    if (!rows.length) continue;
    if (all.some((l) => !test(l))) kids.push(h('div', { class: 'group-title', text: title }));
    kids.push(...rows.map((l) => row(ctx, l)));
  }
  card.replaceChildren(...kids);
}
