"""Bookings: "I want the W7900 at this time". Stored in the `booking` table; the 30 s ticker turns a
booking into a lease 5 minutes before it starts. Rules (Saturday, clash) are in docs/COMPUTE-BROKER.md."""

import math
import threading
import traceback
import uuid

from . import calrules

SCHEMA = """
CREATE TABLE IF NOT EXISTS booking(id TEXT PRIMARY KEY, who TEXT, what TEXT, priority TEXT, start REAL,
  minutes REAL, repeat TEXT, exclusive INTEGER, state TEXT, lease_id TEXT, reason TEXT, created REAL,
  series TEXT);
"""
RANK = {"low": 0, "normal": 1, "high": 2, "owner": 3}
REPEATS = ("", "daily", "weekdays", "weekly")
LEAD_S, LATE_S, PAST_S, HORIZON = 300, 900, 60, 14   # wake lead, "found late" limit, past grace, repeats checked
AHEAD_S = 400 * 86400   # nothing further ahead than this (also keeps the date maths in range)
LEASE_MAX_MIN = 1440    # the lease API's own limit (leases.MAX_MINUTES)
OPEN = ("booked", "active")


class Refused(Exception):
    """A booking rule said no: code is saturday, past or clash; next_free is an epoch or None."""

    def __init__(self, code, message, next_free=None):
        super().__init__(message)
        self.code, self.next_free = code, next_free


def clean(body):
    """Validate a POST body -> (who, what, start, minutes, priority, repeat, exclusive) or ValueError."""
    who = body.get("who")
    if not isinstance(who, str) or not who.strip():
        raise ValueError("who is required")
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)    # noqa: E731
    if not num(body.get("start")):
        raise ValueError("start is required (epoch seconds)")
    minutes = body.get("minutes")
    if not num(minutes) or not 1 <= minutes <= 1440:
        raise ValueError("minutes must be a number between 1 and 1440")
    priority, repeat = body.get("priority") or "normal", body.get("repeat") or ""
    if priority not in RANK:
        raise ValueError("priority must be one of low, normal, high, owner")
    if repeat not in REPEATS:
        raise ValueError("repeat must be one of daily, weekdays, weekly")
    return (who.strip(), str(body.get("what") or ""), float(body["start"]), minutes, priority, repeat,
            bool(body.get("exclusive")))


class Bookings:
    """All booking logic; every method takes `now`. Needs the broker app (store, leases, notifier, cfg)."""

    def __init__(self, app):
        self.app, self.store = app, app.store
        self.tz = app.cfg.get("tz") or "Asia/Kolkata"
        self.lock = threading.RLock()   # HTTP threads and the ticker share the table

    # -- reading --------------------------------------------------------
    @staticmethod
    def public(row, start=None):
        """A booking row as the API shows it (one occurrence when `start` is given)."""
        s = row["start"] if start is None else start
        out = {k: row[k] for k in ("id", "who", "what", "priority", "minutes", "repeat", "state", "lease_id",
                                   "reason", "created")}
        out.update(start=s, end=s + row["minutes"] * 60, exclusive=bool(row["exclusive"]),
                   series=row.get("series") or row["id"])
        return out

    def get(self, bid):
        """One booking dict, or None."""
        rows = self.store.rows("SELECT * FROM booking WHERE id=?", (bid,))
        return rows[0] if rows else None

    def occurrences(self, row, frm, to, cap=400):
        """[(start, end)] of a booking's occurrences overlapping [frm, to), repeats expanded."""
        out, s, dur = [], row["start"], row["minutes"] * 60
        while s < to and len(out) < cap:
            if s + dur > frm:
                out.append((s, s + dur))
            s = calrules.next_start(s, row["repeat"], self.tz) if row["repeat"] else to
            if s is None:
                break
        return out

    def listing(self, frm, to):
        """{"bookings": [...], "blocked": [...]} for a time range."""
        rows = self.store.rows("SELECT * FROM booking WHERE state != 'cancelled' ORDER BY start")
        items = [self.public(r, s) for r in rows for s, _ in self.occurrences(r, frm, to)]
        items.sort(key=lambda b: b["start"])
        return {"bookings": items, "blocked": calrules.blocked(frm, to, self.tz)}

    # -- creating -------------------------------------------------------
    def _slots(self, start, minutes, repeat):
        slots = [start]
        for _ in range(HORIZON - 1 if repeat else 0):
            slots.append(calrules.next_start(slots[-1], repeat, self.tz))
        return slots

    def create(self, who, what, start, minutes, now, priority="normal", repeat="", exclusive=False):
        """Check the rules and store the booking; raises Refused. Bumped bookings get a push."""
        with self.lock:
            return self._create(who, what, start, minutes, now, priority, repeat, exclusive)

    def _create(self, who, what, start, minutes, now, priority, repeat, exclusive):
        if start < now - PAST_S:
            raise Refused("past", "that start time is already past", now)
        if start > now + AHEAD_S:
            raise ValueError("start is more than 400 days ahead")
        slots = self._slots(start, minutes, repeat)
        for s in slots:
            if calrules.spans_saturday(s, minutes, self.tz):
                raise Refused("saturday", "bookings cannot start or run on a Saturday (power cut)",
                              calrules.next_free(s, minutes, self.tz))
        bump = self._clashes(slots, minutes, priority, exclusive)
        bid = uuid.uuid4().hex[:8]
        for old in bump:
            self.store.run("UPDATE booking SET state='cancelled', reason=? WHERE id=?",
                           ("bumped by %s" % bid, old["id"]))
            self.store.log(now, "booking_bumped", old["who"], "%s by %s" % (old["id"], bid))
            self.app.notifier.send("info", "Booking bumped", "%s's booking %s was bumped by %s's %s booking"
                                   % (old["who"], old["id"], who, priority))
        self.store.run("INSERT INTO booking VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (bid, who, what, priority, start, minutes, repeat, 1 if exclusive else 0, "booked", None, "",
                        now, bid))
        self.store.log(now, "booking_created", who, "%s %s min%s (%s)" % (bid, minutes, " " + repeat if repeat else "", what))
        return self.public(self.get(bid))

    def _clashes(self, slots, minutes, priority, exclusive):
        """Existing bookings the newcomer bumps; raises Refused when one outranks or ties it."""
        lo, hi = slots[0], slots[-1] + minutes * 60
        bump = {}
        for row in self.store.rows("SELECT * FROM booking WHERE state IN ('booked','active')"):
            if not (exclusive or row["exclusive"]):
                continue
            for s, e in self.occurrences(row, lo, hi):
                mine = [x for x in slots if x < e and x + minutes * 60 > s]
                if not mine:
                    continue
                if row["state"] == "active" or RANK[row["priority"]] >= RANK[priority]:
                    free = e
                    if calrules.spans_saturday(free, minutes, self.tz):
                        free = calrules.next_free(free, minutes, self.tz)
                    raise Refused("clash", "clashes with %s's booking %s (%s priority)"
                                  % (row["who"], row["id"], row["priority"]), free)
                bump[row["id"]] = row
        return list(bump.values())

    # -- cancelling -----------------------------------------------------
    def cancel(self, bid, now):
        """Cancel a booking (a series entirely); a running one also releases its lease."""
        with self.lock:
            row = self.get(bid)
            if row is None:
                raise LookupError("no such booking")
            if row["state"] in OPEN:
                self.store.run("UPDATE booking SET state='cancelled', reason='cancelled' WHERE id=?", (bid,))
                self.store.log(now, "booking_cancelled", row["who"], bid)
                if row["state"] == "active" and row["lease_id"]:
                    self.app.leases.release(row["lease_id"], now)
            return self.public(self.get(bid))

    # -- ticker ---------------------------------------------------------
    def tick(self, now):
        """Every 30 s: start due bookings, close those whose lease ended or was refused."""
        with self.lock:
            self._tick(now)

    def _tick(self, now):
        due = "SELECT * FROM booking WHERE state='booked' AND start <= ? ORDER BY start"
        for row in self.store.rows(due, (now + LEAD_S,)):
            try:     # one bad row must not stop the bookings after it from firing
                self._fire(row, now)
            except Exception:
                traceback.print_exc()
        for row in self.store.rows("SELECT * FROM booking WHERE state='active'"):
            self._settle(row, now)

    def _advance(self, row):
        """Move a repeating booking to its next occurrence (one-offs: None)."""
        nxt = calrules.next_start(row["start"], row["repeat"], self.tz) if row["repeat"] else None
        if nxt is not None:
            self.store.run("UPDATE booking SET start=? WHERE id=?", (nxt, row["id"]))
        return nxt

    def _record(self, row, now, state, reason="", lease_id=None):
        """An occurrence of a series as its own row; a one-off just changes state in place."""
        if not row["repeat"]:
            self.store.run("UPDATE booking SET state=?, reason=?, lease_id=? WHERE id=?",
                           (state, reason, lease_id, row["id"]))
            return row["id"]
        oid = uuid.uuid4().hex[:8]
        self.store.run("INSERT INTO booking VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (oid, row["who"], row["what"], row["priority"], row["start"], row["minutes"], "",
                        row["exclusive"], state, lease_id, reason, now, row["id"]))
        return oid

    def _fire(self, row, now):
        if now - row["start"] > LATE_S:
            self._miss(row, now, "broker was down at the start time", notify=False)
            self._advance(row)
            return
        lease = self.app.leases.create(row["who"], row["what"] or "booking %s" % row["id"],
                                       min(row["minutes"] + LEAD_S / 60, LEASE_MAX_MIN), now, row["priority"],
                                       exclusive=bool(row["exclusive"]))
        if lease["state"] == "queued":   # still queued when the slot is over -> missed, not run a day later
            self.app.leases._set(lease["id"], until=row["start"] + row["minutes"] * 60)
        self._record(row, now, "active", "", lease["id"])
        self.store.log(now, "booking_started", row["who"], "%s -> lease %s" % (row["id"], lease["id"]))
        self._advance(row)

    def _miss(self, row, now, reason, notify=True):
        self._record(row, now, "missed", reason)
        self.store.log(now, "booking_missed", row["who"], "%s: %s" % (row["id"], reason))
        if notify:
            self.app.notifier.send("action", "Booking missed", "%s's booking %s: %s" % (row["who"], row["id"], reason))

    def _settle(self, row, now):
        lease = self.app.leases.get(row["lease_id"]) if row["lease_id"] else None
        state = lease["state"] if lease else "ended"
        if state == "refused":
            self._set(row, now, "missed", lease.get("reason") or "wake refused", True)
        elif state == "ended":
            if lease and lease.get("ready_at") is None and lease.get("how") == "expired":
                why = ("it stayed queued behind another lease" if lease.get("code") == "queued"
                       else "the box never became ready")
                self._set(row, now, "missed", why, True)
            else:
                self._set(row, now, "done", "", False)

    def _set(self, row, now, state, reason, push):
        self.store.run("UPDATE booking SET state=?, reason=? WHERE id=?", (state, reason, row["id"]))
        if state == "missed":
            self.store.log(now, "booking_missed", row["who"], "%s: %s" % (row["id"], reason))
        if push:
            self.app.notifier.send("action", "Booking missed", "%s's booking %s: %s" % (row["who"], row["id"], reason))

    # -- idle blocker ---------------------------------------------------
    def idle_blockers(self, now):
        """['a booking starts in N min'] when the next booking is within 60 min."""
        rows = self.store.rows("SELECT MIN(start) AS s FROM booking WHERE state='booked' AND start <= ?",
                               (now + 3600,))
        s = rows[0]["s"] if rows else None
        return [] if s is None else ["a booking starts in %d min" % max(0, math.ceil((s - now) / 60))]
