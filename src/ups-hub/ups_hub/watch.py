"""The dead-man: notice when home stops pushing, say what it was last doing,
and report what happened once it is back.

Home's internet is on the UPS, so silence means the Jetson, its internet or
the UPS output itself is down. Which one the hub can't see -- but the last
snapshot says whether the UPS was on battery (a power cut running its course:
the battery is weak, the output goes off within minutes) or on mains (nothing
should have gone quiet: worth a look now). No Saturday mute: the Jetson stays
on through the Saturday cut, so silence then is as real as any other day.

The back-online report waits until the Jetson has drained its backlog, so it
is written from the rows it buffered while away."""

import threading
import time

from ups_dash import logtext

from . import notify

SILENT_SEC = 180         # matches Gatus' 3 x 1 min on the old direct check
TICK_SEC = 10
REPORT_KINDS = ("ups_status", "box_state", "transfer_cause", "ups_park_armed",
                "ups_parked", "park_failed", "no_power_on", "box_rehibernated",
                "box_powered_on", "box_stuck_pre_os", "box_power_cycled",
                "manual_wake", "collector_started", "episode_start", "episode_end")
REPORT_MAX = 12


def _hm(ts):
    return time.strftime("%H:%M", time.localtime(ts))


def _dur(sec):
    sec = int(max(0, sec))
    return "%d min" % round(sec / 60.0) if sec < 5400 else \
        "%d h %02d min" % (sec // 3600, (sec % 3600) // 60)


def classify(snap):
    """(power_cut, one-line context) from the last snapshot before silence."""
    snap = snap or {}
    ups = snap.get("ups") or {}
    park = snap.get("park") or {}
    box = (snap.get("box") or {}).get("state")
    charge = snap.get("charge")
    if isinstance(charge, dict):
        charge = charge.get("pct")
    bits = ["UPS %s" % (ups.get("status") or "?")]
    if isinstance(charge, (int, float)):
        bits.append("%d%%" % charge)
    if box:
        bits.append("box %s" % box)
    phase = park.get("phase")
    if phase and phase != "idle":
        bits.append("park %s" % phase)
    power_cut = bool(ups.get("on_battery")) or (phase not in (None, "idle"))
    return power_cut, ", ".join(bits)


def report(store, since, until):
    rows = [r for r in store.events_before(until + 1, 400, since - 60)
            if r.get("kind") in REPORT_KINDS]
    rows.reverse()                                   # oldest first
    lines = []
    for r in rows[-REPORT_MAX:]:
        d = logtext.describe(r)
        lines.append("%s %s: %s" % (_hm(d["ts"]), d["label"], d["text"]))
    if len(rows) > REPORT_MAX:
        lines.insert(0, "(%d earlier lines in the power log)" % (len(rows) - REPORT_MAX))
    return "\n".join(lines) or "Nothing logged while it was away: the Jetson itself was down or offline."


class Watch(object):
    def __init__(self, live, store, ntfy, jetson_url, hub_url):
        self.live, self.store, self.ntfy = live, store, ntfy
        self.jetson_url, self.hub_url = jetson_url, hub_url
        s = live.saved()
        self.silent_since = s.get("silent_since")      # survives a hub restart
        self.silent_snap = s.get("silent_snap")
        self.tick = time.time()

    def start(self):
        threading.Thread(target=self._run, name="ups-hub-watch", daemon=True).start()

    def state(self, now=None):
        now = now or time.time()
        return {"hub": "ok" if now - self.tick < 4 * TICK_SEC else "stalled",
                "home": "silent" if self.silent_since else "live",
                "age": round(self.live.age(now), 1),
                "silent_since": self.silent_since, "backlog": self.live.backlog}

    def _send(self, title, body, prio, tags):
        n = self.ntfy
        notify.post(n["url"], n["topic"], n["token_file"], title, body, prio, tags)

    def _run(self):
        last_save = 0
        while True:
            try:
                self.step(time.time())
                if time.time() - last_save > 60:
                    last_save = time.time()
                    self._persist()
            except Exception as exc:
                print("[ups-hub] watch error: %s" % exc, flush=True)
            time.sleep(TICK_SEC)

    def _persist(self):
        self.live.save({"silent_since": self.silent_since, "silent_snap": self.silent_snap})

    def step(self, now):
        self.tick = now
        age = self.live.age(now)
        if not self.silent_since and age > SILENT_SEC:
            self.silent_since = self.live.last_push
            snap = self.live.snapshot()
            power_cut, ctx = classify(snap)
            self.silent_snap = {"power_cut": power_cut, "ctx": ctx}
            self._persist()
            if power_cut:
                self._send("Home offline (power cut)",
                           "Since %s. Last seen on battery (%s). Expected while the UPS battery is "
                           "weak: its output, and the home internet with it, goes off "
                           "within minutes. You'll get a report when it's back." % (_hm(self.silent_since), ctx),
                           2, "electric_plug")   # expected: silent (low priority)
            else:
                self._send("Home silent since %s" % _hm(self.silent_since),
                           "No word from the Jetson for %s, and it was last on mains "
                           "(%s). The Jetson, the home internet or the hub path is down.\n"
                           "Jetson: %s" % (_dur(age), ctx, self.jetson_url),
                           4, "warning")
        elif self.silent_since and age < 30 and not self.live.backlog:
            since, until = self.silent_since, now
            ctx = (self.silent_snap or {}).get("ctx") or "?"
            self.silent_since, self.silent_snap = None, None
            self._persist()
            self._send("Home back after %s" % _dur(until - since),
                       "Silent %s to %s. Last seen: %s.\n\n%s\n\nView: %s"
                       % (_hm(since), _hm(until), ctx, report(self.store, since, until),
                          self.hub_url), 2, "white_check_mark")
