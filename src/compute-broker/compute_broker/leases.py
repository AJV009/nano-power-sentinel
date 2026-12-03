"""Leases: "I need the W7900 for N minutes". Records them, wakes the box, tracks ready/expiry."""

import threading
import uuid

from . import guard

RETRY_S = 30          # a waiting lease asks the Jetson again this often
WAKING_MAX_S = 300    # waking longer than this goes back to waiting (no_response)
MIN_MINUTES, MAX_MINUTES = 1, 1440
QUEUE_MAX_S = 86400   # a queued lease that is never granted ends after a day
LIVE = ("waiting", "waking", "ready")
OPEN = LIVE + ("queued", "paused")
NEW_COLS = {"exclusive": "INTEGER", "checkpointable": "INTEGER", "pause_cmd": "TEXT", "resume_cmd": "TEXT",
            "pinned": "INTEGER", "paused_at": "REAL", "minutes": "REAL", "preempted_by": "TEXT"}


class Conflict(Exception):
    """The lease is in a state that does not allow this (renewing an ended lease)."""


def check_minutes(value):
    """Return minutes as a number in 1..1440, or raise ValueError with a clear message."""
    if value is None:
        raise ValueError("minutes is required (1 to 1440)")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("minutes must be a number between 1 and 1440")
    if not MIN_MINUTES <= value <= MAX_MINUTES:
        raise ValueError("minutes must be between %d and %d, got %s" % (MIN_MINUTES, MAX_MINUTES, value))
    return value


class Leases:
    """All lease transitions. Every method takes `now` so tests can drive a fake clock."""

    def __init__(self, store, jetson, notifier, gpu_busy=None, gpu_busy_max=5):
        self.store = store
        self.jetson = jetson
        self.notifier = notifier
        self.gpu_busy = gpu_busy or (lambda: None)   # () -> busy % from the hub, or None
        self.gpu_busy_max = gpu_busy_max
        self.on_change = None   # optional fn(now): called after a lease is created, ends or is refused
        # held only around "check the holders, then take the box" so two threads cannot both start an
        # exclusive lease; never held across a network call
        self.lock = threading.RLock()
        store.add_columns("lease", NEW_COLS)

    def _changed(self, now):
        if self.on_change:
            self.on_change(now)

    def _set(self, lease_id, **cols):
        """UPDATE any lease columns, including the queue ones the Store's FIELDS list does not know."""
        self.store.run("UPDATE lease SET %s WHERE id=?" % ",".join(c + "=?" for c in cols),
                       list(cols.values()) + [lease_id])

    def _move(self, lease_id, states, **cols):
        """UPDATE only while the lease is still in one of `states`; False when it moved on meanwhile
        (e.g. released by an HTTP thread during the ticker's Jetson call), so it is never revived."""
        cur = self.store.run("UPDATE lease SET %s WHERE id=? AND state IN (%s)" % (
            ",".join(c + "=?" for c in cols), ",".join("?" * len(states))),
            list(cols.values()) + [lease_id] + list(states))
        return cur.rowcount > 0

    def rows(self, states=OPEN):
        """Lease rows in the given states, oldest first."""
        return self.store.rows("SELECT * FROM lease WHERE state IN (%s) ORDER BY asked" % ",".join("?" * len(states)),
                               tuple(states))

    def create(self, who, what, minutes, now, priority="normal", user=False, exclusive=False,
               checkpointable=False, pause_cmd="", resume_cmd=""):
        """Record a lease; wake the box, or queue it behind a conflicting one; return the lease dict."""
        minutes = check_minutes(minutes)
        lease_id = uuid.uuid4().hex[:8]
        with self.lock:   # insert (as waiting = live) and the holder check are one step
            self.store.add_lease(id=lease_id, who=who or "?", what=what or "", priority=priority or "normal",
                                 asked=now, until=now + minutes * 60, state="waiting", reason="",
                                 code="", user=1 if user else 0, try_at=now)
            self._set(lease_id, exclusive=int(bool(exclusive)), checkpointable=int(bool(checkpointable)),
                      pause_cmd=pause_cmd or "", resume_cmd=resume_cmd or "", pinned=0, minutes=minutes)
            lease = self.store.get_lease(lease_id)
            queued = bool(guard.blockers(lease, self._others(lease_id)))
            if queued:
                self._set(lease_id, state="queued", until=now + QUEUE_MAX_S, code="queued",
                          reason="queued behind another lease")
        self.store.log(now, "lease_created", who, "%s for %s min (%s)" % (lease_id, minutes, what or ""))
        if queued:
            self.store.log(now, "lease_queued", who, lease_id)
        else:
            self._try_wake(lease, now)
        self._changed(now)
        return self.get(lease_id)

    def _others(self, lease_id):
        return [x for x in self.rows(LIVE) if x["id"] != lease_id]

    def grant(self, lease_id, now):
        """A queued lease starts now (its `until` clock begins here), then the normal wake path.
        Re-checks the holders under the lock; returns False (nothing changed) when it is still blocked."""
        with self.lock:
            lease = self.store.get_lease(lease_id)
            if lease is None or lease["state"] != "queued" or guard.blockers(lease, self._others(lease_id)):
                return False
            self._set(lease_id, state="waiting", until=now + (lease["minutes"] or 1) * 60, reason="", code="",
                      try_at=now)
        self.store.log(now, "lease_granted", lease["who"], lease_id)
        self._try_wake(self.store.get_lease(lease_id), now)
        return True

    def mark_paused(self, lease_id, by, now):
        """Freeze a ready lease: its remaining time stops running."""
        self._set(lease_id, state="paused", paused_at=now, preempted_by=by or "")
        self.store.log(now, "lease_paused", self.store.get_lease(lease_id)["who"], "%s for %s" % (lease_id, by))

    def mark_resumed(self, lease_id, now, check=True):
        """Back to ready with the time that was left when it was paused. With `check`, refuses (False)
        while a live lease still blocks it, so a resume can never overlap a new exclusive lease."""
        with self.lock:
            lease = self.store.get_lease(lease_id)
            if lease is None or lease["state"] != "paused":
                return False
            if check and guard.blockers(lease, self._others(lease_id)):
                return False
            left = max(lease["until"] - (lease["paused_at"] or now), 0)
            self._set(lease_id, state="ready", until=now + left, paused_at=None, preempted_by="")
        self.store.log(now, "lease_resumed", lease["who"], "%s with %d s left" % (lease_id, left))
        return True

    def unresume(self, lease_id, by, now):
        """Undo mark_resumed after the resume command failed: paused again, same time left."""
        self._set(lease_id, state="paused", paused_at=now, preempted_by=by or "")
        self.store.log(now, "lease_paused", self.store.get_lease(lease_id)["who"], "%s: resume failed" % lease_id)

    def requeue(self, lease_id, now):
        """Send an active lease back to the queue (owner undo of a pre-emption)."""
        self._set(lease_id, state="queued", until=now + QUEUE_MAX_S, code="queued", reason="queued behind another lease")
        self.store.log(now, "lease_queued", self.store.get_lease(lease_id)["who"], lease_id)

    def get(self, lease_id):
        """The lease dict, or None."""
        lease = self.store.get_lease(lease_id)
        return self._public(lease) if lease else None

    def active(self):
        """Active leases (waiting, waking, ready)."""
        return [self._public(x) for x in self.store.active_leases()]

    def renew(self, lease_id, minutes, now):
        """Extend an active lease by `minutes`; ended or refused leases are a Conflict."""
        minutes = check_minutes(minutes)
        lease = self.store.get_lease(lease_id)
        if lease is None:
            raise LookupError("no such lease")
        if lease["state"] not in ("waiting", "waking", "ready"):
            raise Conflict("lease %s is %s and cannot be renewed; ask for a new one"
                           % (lease_id, lease["state"]))
        until = max(lease["until"], now) + minutes * 60
        self.store.update_lease(lease_id, until=until)
        self.store.log(now, "lease_renewed", lease["who"], "%s +%s min" % (lease_id, minutes))
        return self.get(lease_id)

    def release(self, lease_id, now):
        """End a lease now. Releasing an already-ended lease is a no-op."""
        lease = self.store.get_lease(lease_id)
        if lease is None:
            raise LookupError("no such lease")
        if lease["state"] in OPEN:
            self._end(lease, "released", now)
        return self.get(lease_id)

    def tick(self, now):
        """Every ~5 s: expire, retry waiting, promote waking to ready, demote lost boxes."""
        cache = []

        def box():
            if not cache:
                cache.append(self.jetson.status())
            return cache[0]

        for lease in self.rows():
            if lease["state"] == "paused":
                continue   # frozen: no expiry while paused
            if now >= lease["until"]:
                self._end(lease, "expired", now) if lease["state"] == "queued" else self._expire(lease, now)
            elif lease["state"] == "queued":
                continue
            elif lease["state"] == "waiting":
                if now - (lease["try_at"] or 0) >= RETRY_S:
                    self._try_wake(lease, now)
            elif lease["state"] == "waking":
                if box().get("box") == "awake":
                    self._ready(lease, now)
                elif now - (lease["woke_at"] or now) > WAKING_MAX_S:
                    self._wait(lease, "no_response", "the box did not come up within 5 min", now)
            elif lease["state"] == "ready":
                st = box()
                # an unreachable Jetson says nothing about the box, so only a definite answer demotes
                if "error" not in st and st.get("box") != "awake":
                    self.store.log(now, "lease_lost", lease["who"], "%s: box is %s" % (lease["id"], st.get("box")))
                    self._wait(lease, "box_down", "the box went down (%s); waiting for it" % st.get("box"), now,
                               retry_now=True)

    # -- transitions ---------------------------------------------------
    def _try_wake(self, lease, now):
        res = self.jetson.wake(lease["who"], lease["what"] or "lease %s" % lease["id"], bool(lease["user"]))
        if res.get("ok"):
            if self.jetson.status().get("box") == "awake":
                return self._ready(lease, now)
            if self._move(lease["id"], LIVE, state="waking", reason="", code="", woke_at=now, try_at=now):
                self.store.log(now, "wake_sent", lease["who"], lease["id"])
        elif res.get("transient"):
            self._wait(lease, res.get("refused", "refused"), res.get("detail") or res.get("refused", ""), now)
        else:
            reason = res.get("detail") or res.get("refused", "refused")
            if not self._move(lease["id"], LIVE, state="refused", reason=reason, code=res.get("refused", ""),
                              ended_at=now):
                return
            self.store.log(now, "lease_refused", lease["who"], "%s: %s" % (lease["id"], reason))
            self.notifier.send("action", "W7900 wake refused", "%s: %s" % (lease["who"], reason))
            self._changed(now)

    def _wait(self, lease, code, reason, now, retry_now=False):
        changed = (lease["code"], lease["state"]) != (code, "waiting")
        moved = self._move(lease["id"], LIVE, state="waiting", reason=reason, code=code,
                           try_at=now - RETRY_S if retry_now else now)
        if changed and moved:   # log a reason once, not at every 30 s retry
            self.store.log(now, "lease_waiting", lease["who"], "%s: %s" % (lease["id"], reason))

    def _ready(self, lease, now):
        if self._move(lease["id"], LIVE, state="ready", reason="", code="", ready_at=now):
            self.store.log(now, "lease_ready", lease["who"], lease["id"])

    def _end(self, lease, how, now):
        if not self._move(lease["id"], OPEN, state="ended", how=how, ended_at=now):
            return   # already ended by another thread
        self.store.log(now, "lease_ended", lease["who"], "%s %s after %d s" % (lease["id"], how, now - lease["asked"]))
        self._changed(now)
        return True

    def _expire(self, lease, now):
        if not self._end(lease, "expired", now):
            return
        busy = self.gpu_busy()
        if busy is not None and busy >= self.gpu_busy_max:
            self.notifier.send("info", "Lease over, GPU busy",
                               "%s's lease %s ended while the GPU is %d%% busy" % (lease["who"], lease["id"], busy))

    @staticmethod
    def _public(lease):
        out = {k: lease[k] for k in ("id", "who", "what", "priority", "asked", "until", "state",
                                      "reason", "code", "ready_at", "ended_at", "how")}
        out["user"] = bool(lease["user"])
        for k in ("exclusive", "checkpointable", "pinned"):
            out[k] = bool(lease.get(k))
        for k in ("pause_cmd", "resume_cmd", "paused_at", "minutes", "preempted_by"):
            out[k] = lease.get(k)
        return out
