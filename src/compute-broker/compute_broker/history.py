"""Usage history: vitals sampled every minute (7 days), hourly roll-ups (400 days), and the
series the History screen draws. Everything takes `now`; nothing here calls the network except
record_vital (one hub read)."""

import json

SCHEMA = """
CREATE TABLE IF NOT EXISTS hour(ts INTEGER PRIMARY KEY, awake_min REAL, samples INTEGER,
  gpu_avg REAL, gpu_max REAL, load_avg REAL, load_max REAL, power_avg REAL, temp_max REAL,
  leases_max INTEGER, wakes INTEGER, sleeps INTEGER, wall_avg REAL);
CREATE TABLE IF NOT EXISTS vital(ts REAL, json TEXT);
CREATE INDEX IF NOT EXISTS vital_ts ON vital(ts);
"""
VITAL_KEEP_S, HOUR_KEEP_S = 7 * 86400, 400 * 86400
RANGES = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "90d": 90 * 86400}
KEYS = ("awake", "gpu", "gpu_max", "load", "load_max", "power", "wall", "temp", "vram", "cpu", "mem",
        "leases")


def num(x):
    """x when it is a real number (not bool), else None."""
    return None if isinstance(x, bool) or not isinstance(x, (int, float)) else x


def vital_from_snap(snap):
    """The numbers worth keeping from a hub snapshot, or None when the box is not reporting."""
    box = (snap or {}).get("box") or {}
    v = box.get("vitals")
    if not isinstance(v, dict):
        return None
    gpu, cpu, mem = v.get("gpu") or {}, v.get("cpu") or {}, v.get("mem") or {}
    out = {"gpu_busy": gpu.get("busy_pct"), "gpu_w": gpu.get("power_w"), "gpu_c": gpu.get("temp_junction_c"),
           "vram_mb": gpu.get("vram_used_mb"), "cpu_pct": cpu.get("util_pct"), "cpu_c": cpu.get("temp_c"),
           "mem_gb": mem.get("used_gb"), "wall_w": ((snap or {}).get("ups") or {}).get("watts")}
    return {k: x for k, x in out.items() if num(x) is not None}


def record_vital(app, now):
    """Ticker (60 s): store one vitals row when the hub is fresh and the box is awake."""
    rd = app.hub.read(now)
    got = vital_from_snap(rd["snap"]) if rd["fresh"] else None
    if got:
        app.store.run("INSERT INTO vital VALUES(?,?)", (now, json.dumps(got)))
    app.store.run("DELETE FROM vital WHERE ts < ?", (now - VITAL_KEEP_S,))


def sample_point(row):
    """A stored sample row -> (ts, awake 1/0/None, gpu, load, leases)."""
    try:
        d = json.loads(row["json"])
    except ValueError:
        d = {}
    state = d.get("box")
    awake = None if state is None else (1 if state == "awake" else 0)
    return row["ts"], awake, num(d.get("gpu_busy_pct")), num(d.get("load1")), num(d.get("leases"))


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 2) if xs else None


def _max(xs):
    xs = [x for x in xs if x is not None]
    return round(max(xs), 2) if xs else None


def _vitals_between(store, a, b):
    out = []
    for r in store.rows("SELECT ts, json FROM vital WHERE ts >= ? AND ts < ? ORDER BY ts", (a, b)):
        try:
            out.append((r["ts"], json.loads(r["json"])))
        except ValueError:
            pass
    return out


def rollup(store, now, hours=3):
    """Idempotent upsert of the last `hours` hour buckets that have samples."""
    top = int(now // 3600) * 3600
    for h in range(top - (hours - 1) * 3600, top + 1, 3600):
        rows = store.rows("SELECT ts, json FROM sample WHERE ts >= ? AND ts < ? ORDER BY ts", (h, h + 3600))
        if not rows:
            continue
        pts = [sample_point(r) for r in rows]
        before = store.rows("SELECT ts, json FROM sample WHERE ts < ? AND ts >= ? ORDER BY ts DESC LIMIT 1",
                            (h, h - 7200))
        prev = sample_point(before[0])[1] if before else None
        wakes = sleeps = 0
        for _, aw, _, _, _ in pts:
            if aw is None:
                continue
            if prev == 0 and aw == 1:
                wakes += 1
            elif prev == 1 and aw == 0:
                sleeps += 1
            prev = aw
        vit = [v for _, v in _vitals_between(store, h, h + 3600)]
        store.run("INSERT OR REPLACE INTO hour VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            h, float(sum(1 for p in pts if p[1] == 1)), len(pts), _mean([p[2] for p in pts]),
            _max([p[2] for p in pts]), _mean([p[3] for p in pts]), _max([p[3] for p in pts]),
            _mean([v.get("gpu_w") for v in vit]), _max([v.get("gpu_c") for v in vit]),
            _max([p[4] for p in pts]), wakes, sleeps, _mean([v.get("wall_w") for v in vit])))
    store.run("DELETE FROM hour WHERE ts < ?", (now - HOUR_KEEP_S,))


def series(store, rng, now):
    """{"points": [...], "step_s"}: minutes for 24 h, 10-minute means for 7 d, hours beyond."""
    span = RANGES[rng]
    since = now - span
    if span > RANGES["7d"]:
        rows = store.rows("SELECT * FROM hour WHERE ts >= ? ORDER BY ts", (int(since // 3600) * 3600,))
        pts = [{"ts": r["ts"], "awake": round(min(1.0, (r["awake_min"] or 0) / 60.0), 2), "gpu": r["gpu_avg"],
                "gpu_max": r["gpu_max"], "load": r["load_avg"], "load_max": r["load_max"],
                "power": r["power_avg"], "wall": r["wall_avg"], "temp": r["temp_max"], "vram": None,
                "cpu": None, "mem": None, "leases": r["leases_max"]} for r in rows]
        return {"points": pts, "step_s": 3600}
    step = 60 if span <= RANGES["24h"] else 600
    buckets = {}
    for r in store.rows("SELECT ts, json FROM sample WHERE ts >= ? ORDER BY ts", (since,)):
        ts, aw, gpu, load, leases = sample_point(r)
        buckets.setdefault(int(ts // step) * step, {"s": [], "v": []})["s"].append((aw, gpu, load, leases))
    for ts, v in _vitals_between(store, since, now + 1):
        buckets.setdefault(int(ts // step) * step, {"s": [], "v": []})["v"].append(v)
    pts = []
    for t in sorted(buckets):
        s, v = buckets[t]["s"], buckets[t]["v"]

        def vm(k, f=_mean):
            return f([x.get(k) for x in v])
        pts.append({"ts": t, "awake": _mean([x[0] for x in s]), "gpu": _mean([x[1] for x in s]),
                    "gpu_max": _max([x[1] for x in s]), "load": _mean([x[2] for x in s]),
                    "load_max": _max([x[2] for x in s]), "power": vm("gpu_w"), "wall": vm("wall_w"),
                    "temp": vm("gpu_c", _max), "vram": vm("vram_mb"), "cpu": vm("cpu_pct"),
                    "mem": vm("mem_gb"), "leases": _max([x[3] for x in s])})
    return {"points": pts, "step_s": step}


def zone(name):
    """A tzinfo for the broker's zone; a box without tzdata falls back to a fixed offset."""
    from datetime import timedelta, timezone
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone(timedelta(hours=5.5)) if name == "Asia/Kolkata" else timezone.utc


def _days(a, b, tz):
    """Local calendar days touched by [a, b) as [(label, start_epoch, end_epoch)]."""
    from datetime import datetime, timedelta
    d = datetime.fromtimestamp(a, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    while d.timestamp() < b:
        nxt = (d + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        out.append((d.strftime("%Y-%m-%d"), d.timestamp(), nxt.timestamp()))
        d = nxt
    return out


def usage(store, rng, now, tz):
    """Hours used per caller, per local day, and the lease spans, from the lease table. A lease
    counts from the moment it was ready until it ended (or now), clipped to the range."""
    since = now - RANGES[rng]
    spans = []
    for r in store.rows("SELECT who, what, state, ready_at, ended_at FROM lease WHERE ready_at IS NOT NULL "
                        "AND ready_at < ? AND COALESCE(ended_at, ?) > ? ORDER BY ready_at DESC LIMIT 500",
                        (now, now, since)):
        spans.append({"who": r["who"], "what": r["what"], "state": r["state"],
                      "start": max(r["ready_at"], since), "end": min(r["ended_at"] or now, now)})
    callers = {}
    for s in spans:
        c = callers.setdefault(s["who"], {"who": s["who"], "hours": 0.0, "leases": 0})
        c["hours"] += (s["end"] - s["start"]) / 3600.0
        c["leases"] += 1
    days = []
    for label, a, b in _days(since, now + 1, tz):
        lease_s = sum(max(0, min(s["end"], b) - max(s["start"], a)) for s in spans)
        hrs = store.rows("SELECT SUM(awake_min) m, SUM(wakes) w, SUM(sleeps) s FROM hour "
                         "WHERE ts >= ? AND ts < ?", (a, b))[0]
        days.append({"day": label, "start": a, "lease_h": round(lease_s / 3600.0, 2),
                     "awake_h": round((hrs["m"] or 0) / 60.0, 2), "wakes": hrs["w"] or 0,
                     "sleeps": hrs["s"] or 0})
    ranked = sorted(callers.values(), key=lambda c: -c["hours"])
    for c in ranked:
        c["hours"] = round(c["hours"], 2)
    return {"range": rng, "callers": ranked, "days": days, "spans": spans}
