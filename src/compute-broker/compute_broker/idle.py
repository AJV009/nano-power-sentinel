"""The idle rule: put the box to sleep after N quiet minutes. Unknown is never "idle"."""

import json
import math

USER_IDLE_MIN_S = 60       # someone typing in the last minute blocks, whatever the timer says
MODES = ("on", "off", "dry")


def _num(x):
    return None if isinstance(x, bool) or not isinstance(x, (int, float)) else x


def evaluate(hub_read, leases, cfg, extra=None):
    """Return (blockers, numbers): why the box is NOT idle right now, in plain words.
    `extra` is an optional list of more blocker texts (e.g. an upcoming booking)."""
    if not hub_read["fresh"]:
        return ["state unknown: %s" % hub_read["why"]], {}
    snap = hub_read["snap"]
    box = snap.get("box") or {}
    ups = snap.get("ups") or {}
    vitals = box.get("vitals") or {}
    act = vitals.get("activity")
    nums = {"box": box.get("state")}
    why = list(extra or [])
    if box.get("state") != "awake":
        why.append("the box is %s, not awake" % box.get("state"))
    if not ups.get("ok"):
        why.append("the UPS is not readable")
    elif ups.get("on_battery"):
        why.append("the UPS is on battery")
    if (snap.get("park") or {}).get("phase"):
        why.append("a park is in progress")
    if leases:
        why.append("a lease is active (%s)" % ", ".join(x["who"] for x in leases))
    if not isinstance(act, dict):
        why.append("no activity report from the box")
        return why, nums
    user_idle = _num(act.get("user_idle_s"))
    gpu = _num((vitals.get("gpu") or {}).get("busy_pct"))
    gpu = _num(act.get("gpu_busy_pct")) if gpu is None else gpu
    load1, load15 = _num(act.get("load1")), _num(act.get("load15"))
    nums.update(user_idle_s=user_idle, gpu_busy_pct=gpu, load1=load1, load15=load15,
                inhibited=act.get("inhibited"), leases=len(leases))
    if user_idle is None:
        why.append("input activity unknown")
    elif user_idle < USER_IDLE_MIN_S:
        why.append("someone was active %d s ago" % user_idle)
    if gpu is None:
        why.append("GPU use unknown")
    elif gpu >= cfg["gpu_busy_max"]:
        why.append("GPU is %d%% busy" % gpu)
    procs = [p.get("comm", "?") for p in act.get("gpu_procs") or [] if isinstance(p, dict)]
    procs = [p for p in procs if p not in cfg["ignore_procs"]]
    if act.get("gpu_procs") is None:
        why.append("GPU processes unknown")
    elif procs:
        why.append("GPU in use by %s" % ", ".join(sorted(set(procs))))
    if load1 is None or load15 is None:
        why.append("CPU load unknown")
    elif load1 >= cfg["load_max"] or load15 >= cfg["load_max"]:
        why.append("CPU load is %.2f / %.2f" % (load1, load15))
    if act.get("inhibited") is not False:
        why.append("a sleep inhibitor is held" if act.get("inhibited") else "inhibitor state unknown")
    return why, nums


class Idle:
    """tick(now) once a minute. idle_since lives in memory only: a restart starts the timer at zero."""

    def __init__(self, store, jetson, hub, leases, cfg, notifier):
        self.store, self.jetson, self.hub = store, jetson, hub
        self.leases, self.cfg, self.notifier = leases, cfg, notifier
        self.idle_since = None
        self.blockers = ["no check yet"]
        self._said = set()   # log lines already written for this quiet stretch
        self.blockers_extra = []   # callables (now) -> [blocker text], added by feature modules

    def mode(self):
        """The mode set through POST /idle wins over the env default."""
        return self.store.kv_get("idle_mode") or self.cfg["idle_mode"]

    def set_mode(self, mode, now):
        """Store on/off/dry; raises ValueError for anything else."""
        if mode not in MODES:
            raise ValueError("mode must be one of on, off, dry")
        self.store.kv_set("idle_mode", mode)
        self.store.log(now, "idle_mode", "broker", mode)

    def tick(self, now):
        """Evaluate once; sleep the box when the quiet window is complete and mode is on."""
        extra = [t for fn in self.blockers_extra for t in fn(now)]
        blockers, nums = evaluate(self.hub.read(now), self.leases.active(), self.cfg, extra)
        self.blockers = blockers
        self.store.add_sample(now, json.dumps(dict(nums, blockers=blockers, mode=self.mode())))
        if blockers:
            self.idle_since = None
            self._said.clear()
            return
        if self.idle_since is None:
            self.idle_since = now
        window = self.cfg["idle_min"] * 60
        if now - self.idle_since < window:
            return
        mode = self.mode()
        why = "idle %g min" % self.cfg["idle_min"]
        if mode == "dry":
            self._once("would", now, "would_sleep", "would sleep the box (%s)" % why)
        elif mode == "on":
            res = self.jetson.sleep("broker", why)
            if res.get("ok"):
                self.store.log(now, "sleep", "broker", why)
                self.notifier.send("routine", "W7900 asleep (idle)", "No use for %g min." % self.cfg["idle_min"])
            else:
                code = res.get("refused", "refused")
                self._once("refused:" + code, now, "sleep_refused",
                           "%s: %s" % (code, res.get("detail") or ""))
        # after any attempt the window starts again; _said keeps the log quiet until a real blocker
        self.idle_since = None if mode != "off" else self.idle_since

    def _once(self, key, now, kind, detail):
        if key not in self._said:
            self._said.add(key)
            self.store.log(now, kind, "broker", detail)

    def status(self, now):
        """Mode, timer and the blockers, for GET /status."""
        left = None
        if self.idle_since is not None:
            left = max(0, math.ceil((self.cfg["idle_min"] * 60 - (now - self.idle_since)) / 60))
        return {"mode": self.mode(), "idle_since": self.idle_since, "minutes_left": left,
                "window_min": self.cfg["idle_min"], "blockers": list(self.blockers)}
