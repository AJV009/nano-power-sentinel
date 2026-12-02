"""Write the rows the Jetson pushes into the hub's copy of telemetry.db.

Every write is an upsert keyed on the Jetson's own keys (event.id,
episode.id, sample (ts, res)), so a batch sent twice -- the uplink retries
until it sees a 200 -- changes nothing. The hub never rolls samples up or
deletes anything: it is the long-term copy the SD card can't afford to be."""

import json

from ups_dash.store import SAMPLE_COLS

EVENT_COLS = ["id", "ts", "kind", "episode_id", "detail"]
EPISODE_COLS = ["id", "started", "ended", "kind", "charge_start", "charge_min",
                "charge_end", "hibernated", "hib_bytes", "hib_secs", "resumed_at",
                "resume_secs", "wake_cause", "summary"]
SAMPLE_ALL = ["ts", "res", "episode_id"] + SAMPLE_COLS
MAX_ROWS = 5000          # per table per request; the uplink sends <= 2000


def _upsert(db, table, cols, rows):
    sql = "INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (
        table, ",".join(cols), ",".join("?" * len(cols)))
    vals = []
    for r in rows:
        if not isinstance(r, dict):
            raise ValueError("%s row is not an object" % table)
        v = [r.get(c) for c in cols]
        if table == "event" and isinstance(v[4], (dict, list)):
            v[4] = json.dumps(v[4])
        vals.append(v)
    db.executemany(sql, vals)
    return len(vals)


def validate(payload):
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise ValueError("expected a v1 payload object")
    for key in ("events", "samples", "episodes", "ring"):
        rows = payload.get(key) or []
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise ValueError("%s must be a list of at most %d rows" % (key, MAX_ROWS))
    for key in ("snapshot", "config"):
        if payload.get(key) is not None and not isinstance(payload[key], dict):
            raise ValueError("%s must be an object" % key)


def apply(store, payload):
    """Store one push. Returns per-table counts. One transaction: a batch is
    stored whole or not at all, so the uplink's cursor can't skip rows."""
    events = payload.get("events") or []
    samples = payload.get("samples") or []
    episodes = payload.get("episodes") or []
    with store._lock:
        db = store._db
        try:
            n = {
                "events": _upsert(db, "event", EVENT_COLS, events),
                "samples": _upsert(db, "sample", SAMPLE_ALL, samples),
                "episodes": _upsert(db, "episode", EPISODE_COLS, episodes),
            }
            db.commit()
        except Exception:
            db.rollback()
            raise
    return n
