/** Tiny fetch wrapper: never throws; returns {ok, status, data}. Paths are relative (no leading slash). */
export async function api(path, method = 'GET', body) {
  try {
    const res = await fetch(path, {
      method, headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body), cache: 'no-store',
    });
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    return { ok: res.ok, status: res.status, data };
  } catch (e) {
    return { ok: false, status: 0, data: { error: 'no connection' } };
  }
}
export const get = (p) => api(p);
export const post = (p, b = {}) => api(p, 'POST', b);
export const del = (p) => api(p, 'DELETE');
/** The error text of a failed reply, in plain words. */
export const errText = (r) => (r.data && r.data.error) || (r.status === 0 ? 'no connection' : 'HTTP ' + r.status);
