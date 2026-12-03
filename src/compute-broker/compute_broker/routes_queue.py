"""Queue routes (tried before the built-in ones, so POST /leases and GET /leases?all=1 are handled here):

  POST /leases {who, what, minutes, priority?, user?, exclusive?, checkpointable?, pause_cmd?, resume_cmd?}
  GET /leases?all=1&from=&to=   every lease incl. ended, newest first, at most 500
  GET /queue   GET /decisions?n=50
  POST /leases/<id>/pin {pinned}   POST /leases/<id>/resume"""

import math

from .queue import Queue

TICK_S = 30   # safety net: a deterministic pass (never a Claude run) in case an event was missed
CAP = 500


def _text(b, key):
    v = b.get(key) or ""
    if not isinstance(v, str):
        raise ValueError("%s must be a string" % key)
    return v


def _num(query, key):
    try:
        v = float(query[key]) if query.get(key) else None
    except ValueError:
        v = float("nan")
    if v is not None and not math.isfinite(v):
        raise ValueError("%s must be a number" % key)
    return v


def idle_blockers(app):
    """Paused and queued leases keep the box up: a paused job is still in the box's memory, waiting
    for its resume (Leases.active() only lists waiting/waking/ready)."""
    def blockers(now):
        rows = app.leases.rows(("paused", "queued"))
        return ["a lease is %s (%s)" % (x["state"], x["who"]) for x in rows]
    return blockers


def install(app, **queue_kw):
    """Create the Queue (extra kwargs for tests: runner, spawn, decide, timeout) and register the routes."""
    q = app.queue = Queue(app, **queue_kw)

    def route(app, method, parts, query, body, now):
        if parts == ["leases"] and method == "POST":
            b = body()
            lease = app.leases.create(str(b.get("who") or "?"), str(b.get("what") or ""), b.get("minutes"), now,
                                      str(b.get("priority") or "normal"), bool(b.get("user")),
                                      bool(b.get("exclusive")), bool(b.get("checkpointable")),
                                      _text(b, "pause_cmd"), _text(b, "resume_cmd"))
            return 200, dict(lease, **{"id": lease["id"], "state": lease["state"]})
        if parts == ["leases"] and method == "GET" and query.get("all") == "1":
            lo, hi = _num(query, "from"), _num(query, "to")
            rows = [x for x in app.store.rows("SELECT * FROM lease ORDER BY asked DESC")
                    if (lo is None or x["asked"] >= lo) and (hi is None or x["asked"] <= hi)]
            return 200, {"leases": [app.leases._public(x) for x in rows[:CAP]]}
        if parts == ["queue"] and method == "GET":
            return 200, q.view()
        if parts == ["decisions"] and method == "GET":
            n = int(_num(query, "n") or 50)
            return 200, {"decisions": q.decisions(max(1, min(n, 500)))}
        if len(parts) == 3 and parts[0] == "leases" and method == "POST":
            if parts[2] == "pin":
                pinned = body().get("pinned")
                if not isinstance(pinned, bool):
                    raise ValueError("pinned must be true or false")
                if app.leases.get(parts[1]) is None:
                    raise LookupError("no such lease")
                app.leases._set(parts[1], pinned=int(pinned))
                return 200, app.leases.get(parts[1])
            if parts[2] == "resume":
                return 200, q.resume_now(parts[1], now)
        return None

    app.routes.append(route)
    if hasattr(app.idle, "blockers_extra"):
        app.idle.blockers_extra.append(idle_blockers(app))
    app.tickers.append((TICK_S, lambda now: q.on_change(now, claude=False)))
