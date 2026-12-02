/* View-only server copy (ups-hub, docs/SPLIT-DESIGN.md).

   The same bundle runs on the Jetson and on the hub. Only the hub answers
   GET api/mirror; on the Jetson it is a 404 and this module does nothing.

   On the hub it shows a bar under the top bar on every tab: how fresh the
   copy is, and a button that opens the real (Jetson) dashboard, where the
   controls live. It also tags <body class="mirror">, which mirror.css uses to
   hide the save bar and control buttons -- the hub refuses them anyway (403),
   hiding them just avoids offering what can't work. */

import { esc } from "./format.js";

const POLL_MS = 10000;
const STALE_SEC = 30;

function ago(sec) {
  if (sec < 90) return `${Math.round(sec)} s ago`;
  if (sec < 5400) return `${Math.round(sec / 60)} min ago`;
  return `${Math.floor(sec / 3600)} h ${Math.round((sec % 3600) / 60)} min ago`;
}

function hm(ts) {
  return new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function barHtml(m) {
  const silent = m.home === "silent";
  const stale = silent || m.age > STALE_SEC;
  const status = silent
    ? `<b>Home silent</b> since ${esc(hm(m.silent_since))}, showing the last data it sent`
    : `<b>Server copy</b> view only · home reported <span class="age">${esc(ago(m.age))}</span>`
      + (m.backlog ? " · catching up on history" : "");
  return `<div class="mirrorbar${stale ? " stale" : ""}" role="status">
      <span class="mtxt">${status}</span>
      <a class="mirror-open" href="${esc(m.jetson_url)}" target="_blank" rel="noopener">
        Open Jetson dashboard ↗</a>
    </div>`;
}

export async function initMirror() {
  let m;
  try {
    const res = await fetch("api/mirror", { cache: "no-store" });
    if (!res.ok) return false;
    m = await res.json();
  } catch (e) {
    return false;
  }
  if (!m || !m.mirror) return false;
  document.body.classList.add("mirror");
  // Told apart from the Jetson's tab and bookmarks: the hub serves its own
  // icons (amber bolt + cloud) at the same paths, and its own manifest.
  document.title = "Power Sentinel ☁ server";
  const fav = document.querySelector('link[rel="icon"]');
  if (fav) { fav.href = "icons/icon-192.png"; fav.type = "image/png"; }
  const slot = document.createElement("div");
  slot.id = "mirror";
  const header = document.querySelector("header.topbar");
  header.insertAdjacentElement("afterend", slot);
  const paint = (data) => { slot.innerHTML = barHtml(data); };
  paint(m);
  setInterval(async () => {
    try {
      const res = await fetch("api/mirror", { cache: "no-store" });
      if (res.ok) paint(await res.json());
    } catch (e) { /* the offline bar already says so */ }
  }, POLL_MS);
  return true;
}
