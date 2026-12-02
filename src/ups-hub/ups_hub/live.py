"""The hub's live state: the last snapshot the Jetson pushed, a short 1 Hz ring
for the Now tab's trend, and the SSE subscribers.

Duck-types the parts of ups_dash's Collector that ups_dash.server's read
routes use (snapshot, subscribe/unsubscribe, ring_since, services), so the hub
serves the Jetson's own handler code instead of a copy of it."""

import collections
import json
import os
import threading
import time

RING_SEC = 3600


class Live(object):
    def __init__(self, state_path):
        self._lock = threading.Lock()
        self._snap = None
        self._ring = collections.deque()
        self._subs = []
        self.config = None              # last GET /api/config the Jetson relayed
        self.backlog = False            # the Jetson still has rows to send
        self.state_path = state_path
        self.started = time.time()
        saved = self._load()
        # last_push survives a hub restart, so a silence that began while the
        # hub was down still alerts; a hub that never heard from home counts
        # from its own start.
        self.last_push = saved.get("last_push") or self.started

    # -- persistence (tiny, written at most once a minute) --------------------

    def _load(self):
        try:
            with open(self.state_path) as fh:
                return json.load(fh)
        except Exception:
            return {}

    def save(self, extra=None):
        data = {"last_push": self.last_push}
        data.update(extra or {})
        tmp = self.state_path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            with open(tmp, "w") as fh:
                json.dump(data, fh)
            os.replace(tmp, self.state_path)
        except Exception:
            pass

    def saved(self):
        return self._load()

    # -- ingest ---------------------------------------------------------------

    def push(self, snapshot, ring, config, backlog):
        now = time.time()
        with self._lock:
            if snapshot:
                self._snap = snapshot
            for row in ring or []:
                if not self._ring or row.get("ts", 0) > self._ring[-1].get("ts", 0):
                    self._ring.append(row)
            while self._ring and self._ring[0].get("ts", 0) < now - RING_SEC:
                self._ring.popleft()
            if config:
                self.config = config
            self.backlog = bool(backlog)
            self.last_push = now
            subs = list(self._subs)
        if snapshot:
            for q in subs:
                try:
                    q.put_nowait(snapshot)
                except Exception:
                    pass

    def age(self, now=None):
        return (now or time.time()) - self.last_push

    # -- the Collector surface ups_dash.server uses ----------------------------

    def snapshot(self):
        with self._lock:
            return self._snap

    def subscribe(self, q):
        with self._lock:
            self._subs.append(q)

    def unsubscribe(self, q):
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    def ring_since(self, since):
        with self._lock:
            return [r for r in self._ring if r.get("ts", 0) >= since]

    @property
    def services(self):
        return (self.snapshot() or {}).get("services")

    @property
    def tunables(self):
        return (self.snapshot() or {}).get("tunables")
