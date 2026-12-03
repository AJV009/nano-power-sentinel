"""Dashboard routes and tickers: /status (with vitals), /history, /usage, /log, plus the files
(static.py) and the owner controls (boxctl.py). `install(app)` is the one hook run.py calls."""

import os

from . import boxctl, history, static

TICK_VITAL_S, TICK_ROLLUP_S = 60, 600
LOG_MAX = 500


def _int(query, name, default, lo, hi):
    try:
        return max(lo, min(hi, int(query.get(name, default))))
    except ValueError:
        raise ValueError("%s must be a whole number" % name)


def tz_name(app):
    """The broker's time zone name (BROKER_TZ, default Asia/Kolkata)."""
    return app.cfg.get("tz") or os.environ.get("BROKER_TZ") or "Asia/Kolkata"


def status(app, now):
    """The built-in /status fields plus `vitals` (live numbers from the hub), `tz`, `hub_fresh`."""
    rd = app.hub.read(now)
    snap = rd["snap"] or {}
    box = snap.get("box") or {}
    vit = box.get("vitals") if isinstance(box.get("vitals"), dict) else None
    return {"now": now, "box": app.jetson.status(), "ups": snap.get("ups"), "leases": app.leases.active(),
            "idle": app.idle.status(now), "log": app.store.recent_log(50), "vitals": vit,
            "hub_fresh": rd["fresh"], "tz": tz_name(app)}


def log_rows(app, query):
    """GET /log?n=&kind=&q=&before= -> rows newest first, the kinds seen, a cursor for the next page."""
    n = _int(query, "n", 100, 1, LOG_MAX)
    where, args = [], []
    if query.get("kind"):
        where.append("kind = ?")
        args.append(query["kind"])
    if query.get("q"):
        like = "%" + query["q"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(who LIKE ? ESCAPE '\\' OR detail LIKE ? ESCAPE '\\' OR kind LIKE ? ESCAPE '\\')")
        args += [like, like, like]
    if query.get("before"):
        where.append("rowid < ?")
        args.append(_int(query, "before", 0, 0, 1 << 60))
    sql = "SELECT rowid AS id, ts, kind, who, detail FROM log%s ORDER BY rowid DESC LIMIT ?" % (
        " WHERE " + " AND ".join(where) if where else "")
    rows = app.store.rows(sql, args + [n])
    kinds = [r["kind"] for r in app.store.rows("SELECT DISTINCT kind FROM log ORDER BY kind")]
    return {"rows": rows, "kinds": kinds, "next": rows[-1]["id"] if len(rows) == n else None}


def route(app, method, parts, query, body, now):
    """Broker route callable for the dashboard's own GET routes."""
    if method != "GET" or len(parts) != 1:
        return None
    name = parts[0]
    if name == "status":
        return 200, status(app, now)
    if name in ("history", "usage"):
        rng = query.get("range", "24h")
        if rng not in history.RANGES:
            raise ValueError("range must be one of 24h, 7d, 30d, 90d")
        if name == "history":
            return 200, history.series(app.store, rng, now)
        return 200, history.usage(app.store, rng, now, history.zone(tz_name(app)))
    if name == "log":
        return 200, log_rows(app, query)
    return None


def install(app):
    """Create the tables, register the routes (files, controls, data) and the two tickers."""
    app.store.ensure(history.SCHEMA)
    history.rollup(app.store, app.clock(), hours=7 * 24)
    app.routes += [static.route, boxctl.route, route]
    app.tickers += [(TICK_VITAL_S, lambda now: history.record_vital(app, now)),
                    (TICK_ROLLUP_S, lambda now: history.rollup(app.store, now))]
