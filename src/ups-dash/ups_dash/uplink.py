"""ups-uplink: copy this Jetson's telemetry to the hub on the server
(docs/SPLIT-DESIGN.md). Every PUSH_SEC it sends one gzip JSON batch:

    snapshot   GET /api/now from the local ups-dash      (the heartbeat)
    ring       GET /api/recent since the last push       (the live 1 Hz trend)
    config     GET /api/config, every CONFIG_SEC          (the hub's Config tab)
    events / samples / episodes   new rows from telemetry.db, read-only, by rowid

Safety: this process only READS. It opens telemetry.db with mode=ro, talks to
ups-dash over loopback, never to NUT, the sentinel or the box. Stopping it
changes nothing on this machine. The database is the buffer: while the hub or
the internet is away the cursor just stops moving, and the backlog goes up in
batches once it is back -- so no extra writes to the SD card per sample.

Cursor: /var/lib/ups-uplink/cursor.json, advanced only after the hub answers
200, written only when it changes. Episodes are mutable (an open one is closed
later), so the open ones and the last few are re-sent every push; the hub
upserts, so a repeat is harmless."""

import gzip
import json
import os
import sqlite3
import time
import urllib.request

PUSH_SEC = 5.0
CONFIG_SEC = 300.0
BATCH = 2000
BACKLOG_PAUSE = 0.5       # between backlog batches: ups-dash keeps its CPU share
MAX_BACKOFF = 60.0
RESEND_EPISODES = 3


class Uplink(object):
    def __init__(self, hub_url, token, db_path, dash_url, cursor_path):
        self.hub = hub_url.rstrip("/") + "/api/ingest"
        self.token = token
        self.db_path = db_path
        self.dash = dash_url.rstrip("/")
        self.cursor_path = cursor_path
        self.cur = self._load()
        self.last_config = 0.0
        self.ring_since = time.time() - 60

    # -- cursor ---------------------------------------------------------------

    def _load(self):
        try:
            with open(self.cursor_path) as fh:
                c = json.load(fh)
            return {k: int(c.get(k) or 0) for k in ("event", "sample", "episode")}
        except Exception:
            return {"event": 0, "sample": 0, "episode": 0}

    def _save(self):
        tmp = self.cursor_path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(self.cur, fh)
        os.replace(tmp, self.cursor_path)

    # -- sources --------------------------------------------------------------

    def _local(self, path, timeout=5):
        try:
            with urllib.request.urlopen(self.dash + path, timeout=timeout) as res:
                return json.loads(res.read().decode("utf-8"))
        except Exception:
            return None

    def _rows(self):
        db = sqlite3.connect("file:%s?mode=ro" % self.db_path, uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            q = lambda sql, a: [dict(r) for r in db.execute(sql, a).fetchall()]
            ev = q("SELECT * FROM event WHERE id > ? ORDER BY id LIMIT ?",
                   (self.cur["event"], BATCH))
            sm = q("SELECT rowid AS _rid, * FROM sample WHERE rowid > ? "
                   "ORDER BY rowid LIMIT ?", (self.cur["sample"], BATCH))
            ep = q("SELECT * FROM episode WHERE id > ? OR ended IS NULL OR id > "
                   "(SELECT COALESCE(MAX(id), 0) - ? FROM episode) ORDER BY id LIMIT ?",
                   (self.cur["episode"], RESEND_EPISODES, BATCH))
        finally:
            db.close()
        return ev, sm, ep

    # -- one push -------------------------------------------------------------

    def build(self, now):
        ev, sm, ep = self._rows()
        backlog = len(ev) >= BATCH or len(sm) >= BATCH
        recent = self._local("/api/recent?since=%f" % self.ring_since) or {}
        payload = {"v": 1, "sent": now, "backlog": backlog,
                   "snapshot": self._local("/api/now"),
                   "ring": recent.get("samples") or [],
                   "events": ev, "episodes": ep,
                   "samples": [{k: v for k, v in r.items() if k != "_rid"} for r in sm]}
        if now - self.last_config > CONFIG_SEC:
            cfg = self._local("/api/config", timeout=8)
            if cfg:
                payload["config"] = cfg
        marks = {"event": ev[-1]["id"] if ev else None,
                 "sample": sm[-1]["_rid"] if sm else None,
                 "episode": max(r["id"] for r in ep) if ep else None}
        return payload, marks

    def send(self, payload):
        body = gzip.compress(json.dumps(payload, default=str).encode("utf-8"))
        req = urllib.request.Request(self.hub, data=body, method="POST", headers={
            "Content-Type": "application/json", "Content-Encoding": "gzip",
            "Authorization": "Bearer " + self.token})
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.loads(res.read().decode("utf-8"))

    def step(self, now):
        """One push. Returns True when there is more backlog to send now."""
        payload, marks = self.build(now)
        self.send(payload)                      # raises on anything but 2xx
        if "config" in payload:
            self.last_config = now
        ring = payload["ring"]
        if ring:
            self.ring_since = max(r.get("ts", 0) for r in ring) + 1e-3
        moved = False
        for k, v in marks.items():
            if v is not None and v > self.cur[k]:
                self.cur[k] = v
                moved = True
        if moved:
            self._save()
        return payload["backlog"]

    def run(self):
        backoff = PUSH_SEC
        print("[ups-uplink] -> %s, cursor %s" % (self.hub, self.cur), flush=True)
        failing = False
        while True:
            t0 = time.time()
            try:
                more = self.step(t0)
                if failing:
                    print("[ups-uplink] hub reachable again", flush=True)
                failing, backoff = False, PUSH_SEC
                time.sleep(BACKLOG_PAUSE if more else max(0.0, PUSH_SEC - (time.time() - t0)))
            except Exception as exc:
                if not failing:
                    print("[ups-uplink] push failed, retrying with backoff: %s" % exc, flush=True)
                failing = True
                time.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF)
