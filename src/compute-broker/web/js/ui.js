/** DOM helpers: h() builds elements with text nodes only (data is never parsed as markup), toast, bottom sheet. */
export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
export const svg = (tag, attrs, ...kids) => {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) el.setAttribute(k, v);
  for (const kid of kids.flat()) if (kid) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
};

let toastEl = null;
/** A short message pill; kind 'bad' for failures. */
export function toast(msg, kind) {
  if (toastEl) toastEl.remove();
  toastEl = h('div', { class: 'toast ' + (kind || ''), role: 'status', text: msg });
  document.body.append(toastEl);
  const mine = toastEl;
  setTimeout(() => { if (mine === toastEl) { mine.remove(); toastEl = null; } }, 3200);
}

/** Open a bottom sheet. build(close) returns the body nodes. Closes on scrim tap or Escape. */
export function sheet(title, build) {
  const scrim = h('div', { class: 'scrim' });
  const box = h('div', { class: 'sheet', role: 'dialog', 'aria-label': title });
  const close = () => { scrim.remove(); box.remove(); document.removeEventListener('keydown', onKey); };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  scrim.addEventListener('click', close);
  document.addEventListener('keydown', onKey);
  box.append(h('h2', { text: title }), ...[build(close)].flat());
  document.body.append(scrim, box);
  return close;
}

/** Run an async action on a button: disables it, toasts the failure, returns the reply. */
export async function act(btn, fn, okMsg) {
  if (btn) btn.disabled = true;
  const r = await fn();
  if (btn) btn.disabled = false;
  if (r && !r.ok) return r;
  if (okMsg) toast(okMsg);
  return r;
}

/** replaceChildren that ignores null / false entries. */
export const fill = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k != null && k !== false));
