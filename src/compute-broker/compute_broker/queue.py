"""The queue: grants waiting leases in priority order, pauses a checkpointable job when the Claude
scheduler (checked by guard.py) says so, and resumes it when the pre-empting lease ends."""

import json
import shlex
import subprocess
import threading

from . import claude_run, guard
from .guard import LIVE, rank

SCHEMA = """
CREATE TABLE IF NOT EXISTS decision(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, trigger TEXT,
  state_json TEXT, decision_json TEXT, applied_json TEXT, rejected_json TEXT, source TEXT);
"""
REMOTE_TIMEOUT_S = 60
RESUME_RETRY_S = 120      # a failed resume is tried again after this long (by the 30 s safety tick)
STATES = LIVE + ("queued", "paused")


def run_remote(argv, timeout):
    """(returncode, output) of one command; the default runner (tests inject a fake)."""
    try:
        res = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return res.returncode, (res.stdout + res.stderr).strip()[-300:]
    except Exception as exc:
        return 1, str(exc)


class Queue:
    """`Queue(app)`; Leases calls on_change(now) whenever a lease is created, ends or is refused."""

    def __init__(self, app, runner=None, spawn=None, decide=None, timeout=120):
        self.app, self.leases, self.store, self.cfg = app, app.leases, app.store, app.cfg
        self.runner = runner or run_remote
        self.spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.decide = decide or claude_run.decide
        self.timeout = timeout
        self.running = False
        self.lock = threading.RLock()
        self._busy = self._again = self._want_claude = False
        self._resume_failed = {}  # lease id -> when its resume command last failed
        self._sig = None          # the conflict the scheduler was last asked about
        self._warned = set()      # resume failures already pushed to the phone
        self.store.ensure(SCHEMA)
        self.leases.on_change = self.on_change

    # -- views ---------------------------------------------------------
    def state(self, now):
        """What the scheduler sees: every open lease, without the command strings."""
        keep = ("id", "who", "what", "priority", "state", "exclusive", "checkpointable", "pinned", "asked",
                "until", "minutes")
        rows = []
        for x in self.leases.rows(STATES):
            r = {k: x.get(k) for k in keep}
            r.update(has_pause_cmd=bool(x.get("pause_cmd")), exclusive=bool(x["exclusive"]),
                     checkpointable=bool(x["checkpointable"]), pinned=bool(x["pinned"]))
            rows.append(r)
        return {"now": now, "leases": rows, "protected": self.cfg.get("protected"),
                "can_pause": bool(self.cfg.get("box_ssh"))}

    def view(self):
        """GET /queue."""
        pub = lambda st: [self.leases._public(x) for x in self.leases.rows((st,))]  # noqa: E731
        return {"queued": pub("queued"), "paused": pub("paused"), "running": self.running}

    def decisions(self, n=50):
        """GET /decisions: newest first, JSON columns parsed."""
        out = []
        for r in self.store.rows("SELECT * FROM decision ORDER BY id DESC LIMIT ?", (n,)):
            for k in ("state_json", "decision_json", "applied_json", "rejected_json"):
                r[k[:-5]] = json.loads(r.pop(k) or "null")
            out.append(r)
        return out

    def _record(self, now, trigger, state, decision, applied, rejected, source):
        self.store.run("INSERT INTO decision(ts,trigger,state_json,decision_json,applied_json,rejected_json,source)"
                       " VALUES(?,?,?,?,?,?,?)",
                       (now, trigger, json.dumps(state), json.dumps(decision), json.dumps(applied),
                        json.dumps(rejected), source))
        self.store.log(now, "decision", "queue", "%s: applied %s, rejected %d" % (source, json.dumps(applied),
                                                                                  len(rejected)))

    # -- deterministic rule ---------------------------------------------
    def on_change(self, now, claude=True):
        """Grant / resume whatever the deterministic rule allows, then ask Claude about a real conflict.
        Never waits for the lock: while another thread holds it (a pause command over ssh can take a
        minute) the holder is told to settle again, so an HTTP request is never stuck behind it."""
        if not self.lock.acquire(blocking=False):
            self._again = True
            self._want_claude = self._want_claude or claude
            return
        try:
            if self._busy:
                self._again = True
                self._want_claude = self._want_claude or claude
                return
            self._busy = True
            try:
                while True:
                    self._again = False
                    self._settle(now)
                    if not self._again:
                        break
            finally:
                self._busy = False
            if claude or self._want_claude:
                self._want_claude = False
                self._maybe_conflict(now)
        finally:
            self.lock.release()

    def _settle(self, now):
        tried = set()
        while True:
            cands = [x for x in self.leases.rows(("queued", "paused")) if x["id"] not in tried]
            cands.sort(key=lambda x: (-rank(x["priority"]), x["asked"]))
            for c in cands:
                tried.add(c["id"])
                if c["state"] == "paused":
                    if now - self._resume_failed.get(c["id"], -1e18) < RESUME_RETRY_S or not self._resume(c, now):
                        continue
                elif self.leases.grant(c["id"], now):
                    self._record(now, "change", {"lease": c["id"]}, None, {"granted": [c["id"]]}, [], "rule")
                else:
                    continue
                break
            else:
                return

    # -- pause / resume ---------------------------------------------------
    def _remote(self, cmd):
        ssh = shlex.split(self.cfg.get("box_ssh") or "")
        if not ssh or not cmd:
            return False, "no BROKER_BOX_SSH or no command"
        rc, out = self.runner(ssh + [cmd], REMOTE_TIMEOUT_S)
        return rc == 0, out

    def _resume(self, lease, now):
        """Claim the box for a paused lease (ready again, checked under the lease lock), then run its
        resume command in the background; a failure pauses it again and retries after RESUME_RETRY_S."""
        if not self.leases.mark_resumed(lease["id"], now):
            return False
        if lease["resume_cmd"]:
            self.spawn(lambda: self._resume_cmd(lease, now))
        else:
            self._warned.discard(lease["id"])
        return True

    def _resume_cmd(self, lease, now):
        ok, out = self._remote(lease["resume_cmd"])
        if ok:
            self._warned.discard(lease["id"])
            self._resume_failed.pop(lease["id"], None)
            return
        if self.store.get_lease(lease["id"])["state"] != "ready":
            return    # released meanwhile: nothing to undo
        self.leases.unresume(lease["id"], lease["preempted_by"], self.app.clock())
        self._resume_failed[lease["id"]] = self.app.clock()
        self.store.log(now, "resume_failed", lease["who"], "%s: %s" % (lease["id"], out))
        if lease["id"] not in self._warned:
            self._warned.add(lease["id"])
            self.app.notifier.send("action", "W7900 resume failed", "%s: %s" % (lease["who"], out[:120]))
        self.on_change(self.app.clock(), claude=False)   # what its claim blocked may start now

    def resume_now(self, lease_id, now):
        """Owner undo: resume a paused lease at once, pin it, send an exclusive pre-empter back to the queue."""
        from .leases import Conflict
        with self.lock:
            p = self.store.get_lease(lease_id)
            if p is None:
                raise LookupError("no such lease")
            if p["state"] != "paused":
                raise Conflict("lease %s is %s, not paused" % (lease_id, p["state"]))
            ok, out = self._remote(p["resume_cmd"]) if p["resume_cmd"] else (True, "")
            if not ok:
                raise Conflict("resume command failed: %s" % out)
            self.leases.mark_resumed(lease_id, now, check=False)   # the owner overrides the queue
            self._resume_failed.pop(lease_id, None)
            self.leases._set(lease_id, pinned=1)
            by = self.store.get_lease(p["preempted_by"]) if p["preempted_by"] else None
            if by and by["exclusive"] and by["state"] in LIVE:
                self.leases.requeue(by["id"], now)
            self._record(now, "owner_resume", {"lease": lease_id}, None, {"resumed": [lease_id]}, [], "owner")
            self.on_change(now, claude=False)
            return self.leases.get(lease_id)

    # -- the Claude scheduler ------------------------------------------------
    def conflicts(self, state):
        """Real conflicts: a queued lease outranks a lease that blocks it, or two queued equal-priority
        exclusive leases. Returns a list of strings (empty = none)."""
        by_id = {x["id"]: x for x in state["leases"]}
        holders = [x for x in by_id.values() if x["state"] in LIVE]
        queued = [x for x in by_id.values() if x["state"] == "queued"]
        out = []
        for q in queued:
            for b in guard.blockers(q, holders):
                if rank(b["priority"]) < rank(q["priority"]):
                    out.append("%s outranks %s" % (q["id"], b["id"]))
            for o in queued:
                if o["id"] > q["id"] and q["exclusive"] and o["exclusive"] and q["priority"] == o["priority"]:
                    out.append("%s ties %s" % (q["id"], o["id"]))
        return sorted(out)

    def _maybe_conflict(self, now):
        if self.running:
            return   # picked up when the run finishes
        state = self.state(now)
        found = self.conflicts(state)
        sig = tuple(found)
        if not found or sig == self._sig:
            self._sig = sig or None
            return
        self._sig = sig
        if not self.cfg.get("scheduler_cmd"):
            self._record(now, "conflict", state, None, {}, [], "rule")
            return
        self.running = True
        self.spawn(lambda: self._run(state, now))

    def _run(self, state, now):
        try:
            dec = self.decide(state, timeout=self.timeout, cmd=self.cfg["scheduler_cmd"])
        except Exception:
            dec = None
        with self.lock:
            try:
                self._finish(dec, state, self.app.clock())
            finally:
                self.running = False
            self.on_change(self.app.clock())

    def _finish(self, dec, state, now):
        if dec is None:   # no usable answer: the deterministic rule already ran, nothing else changes
            self._record(now, "conflict", state, None, {}, [], "rule")
            return
        fresh = self.state(now)
        ok, rejected = guard.check(dec, fresh, self.cfg)
        applied = {"paused": [], "granted": []}
        by_id = {x["id"]: x for x in fresh["leases"]}
        holders = [x for x in by_id.values() if x["state"] in LIVE]
        queued = [x for x in by_id.values() if x["state"] == "queued"]
        gone = set(ok["pause"])
        for pid in ok["pause"]:
            pre = sorted((q for q in queued if rank(q["priority"]) > rank(by_id[pid]["priority"]) and
                          not [b for b in guard.blockers(q, holders) if b["id"] not in gone]),
                         key=lambda q: (-rank(q["priority"]), q["asked"]))
            if not pre:
                rejected.append(("pause " + pid, "pausing it would not free the box for a queued lease"))
                continue
            row = self.store.get_lease(pid)
            done, out = self._remote(row["pause_cmd"])
            if done:
                self.leases.mark_paused(pid, pre[0]["id"], now)
                applied["paused"].append(pid)
            else:
                gone.discard(pid)   # still on the box: later pauses must not count on it being gone
                self.store.log(now, "pause_failed", row["who"], "%s: %s" % (pid, out))
                rejected.append(("pause " + pid, "pause command failed: %s" % out[:120]))
        loud = list(rejected)   # a grant that is merely still blocked is recorded, not pushed
        for gid in ok["grant"]:
            if self.leases.grant(gid, now):   # re-checks the holders itself
                applied["granted"].append(gid)
            elif self.store.get_lease(gid)["state"] == "queued":
                rejected.append(("grant " + gid, "another lease still holds the box"))
        self._record(now, "conflict", state, dec, applied, rejected, "claude")
        if loud or ok["ask_owner"]:
            text = "; ".join(x for x in [ok["ask_owner"] or ""] + ["%s: %s" % r for r in loud] if x)
            self.app.notifier.send("action", "W7900 queue needs you", text[:300])
