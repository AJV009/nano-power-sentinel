"""POST /api/compute/<wake|sleep>: the compute broker's two actions.

WHY NOT /api/control/*: those are a human's buttons. wake is refused by the
interlock exactly when the box needs waking (a `box_absent` episode is open
the whole time it sleeps) and hibernate sets the manual wake hold, which is
right for a person and wrong for an idle sleep. These two have their own
rules and leave the human ones untouched. Spec: docs/COMPUTE-BROKER.md.

Refusal codes (409, with `transient`: true when waiting can fix it)
  wake   ups_unreadable on_battery output_off parked cut_in_flight
         below_gate                                              (transient)
         held other_os                                           (not)
  sleep  not_awake other_os on_battery ups_unreadable parked cut_in_flight
         no_activity_report user_active inhibited

The broker only ever asks; every safety rule is decided here, on the Jetson.
"""

import socket
import time

from . import control, hold, settings, states

PARK_PHASES = (states.PARK_ARMED, states.PARK_PARKED, states.PARK_RETURNING)
# Older than this, the box's activity report says nothing about now.
ACTIVITY_MAX_AGE = 120.0


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _box_state(snap):
    return ((snap or {}).get("box") or {}).get("state") or "unknown"


def _refuse(code, detail, transient):
    return (code, detail, transient)


def _ups_refusal(snap):
    """The UPS facts both actions share: unreadable, on battery, output off."""
    ups = (snap or {}).get("ups") or {}
    if not ups.get("ok"):
        return _refuse("ups_unreadable", "the UPS cannot be read, so mains is unknown", True)
    flags = ups.get("flags") or []          # a list in the live snapshot
    if isinstance(flags, str):
        flags = flags.split()
    if ups.get("on_battery") is True or "OB" in flags:
        return _refuse("on_battery", "the UPS is on battery; the governor owns the box now", True)
    if "OFF" in flags:
        return _refuse("output_off", "the UPS output is off; only its front-panel button fixes that", True)
    return None


def can_wake(snap, wake_hold, user=False):
    """None when a wake may go ahead, else (code, detail, transient). Pure."""
    # What waiting cannot fix comes first, so a caller is told at once
    # instead of queueing behind the battery gate for two hours.
    if wake_hold and not user:
        return _refuse("held", "a person put the box to sleep; only a person wakes it", False)
    if _box_state(snap) == "other_os":
        return _refuse("other_os", "the box is up on another OS", False)
    r = _ups_refusal(snap)
    if r:
        return r
    ups = snap["ups"]
    if ((snap.get("park") or {}).get("phase")) in PARK_PHASES:
        return _refuse("parked", "the UPS park is in flight", True)
    if (snap.get("ups_cut") or {}).get("active"):
        return _refuse("cut_in_flight", "a UPS cut sequence is running", True)
    gate = ((snap.get("tunables") or {}).get("wake_charge_pct"))
    charge = ups.get("charge")
    if _num(gate) and (not _num(charge) or charge < gate):
        return _refuse("below_gate", "battery at %s%%, wake gate is %s%%"
                       % (charge if _num(charge) else "?", gate), True)
    return None


def can_sleep(snap, idle_floor, now=None):
    """None when an idle sleep may go ahead, else (code, detail, transient).
    Pure. Unknown is never idle: a missing or null activity reading refuses."""
    now = now or time.time()
    if not snap:
        return _refuse("ups_unreadable", "no snapshot yet (just restarted)", True)
    state = _box_state(snap)
    if state == "other_os":
        return _refuse("other_os", "a Windows session is never put to sleep", False)
    if state != "awake":
        return _refuse("not_awake", "the box is %s" % state, False)
    ups = (snap or {}).get("ups") or {}
    if ups.get("on_battery") is True:
        return _refuse("on_battery", "on battery: only the governor hibernates the box", True)
    r = _ups_refusal(snap)
    if r:
        return r
    if ((snap.get("park") or {}).get("phase")) in PARK_PHASES:
        return _refuse("parked", "the UPS park is in flight", True)
    if (snap.get("ups_cut") or {}).get("active"):
        return _refuse("cut_in_flight", "a UPS cut sequence is running", True)
    act = ((snap.get("box") or {}).get("vitals") or {}).get("activity")
    if not isinstance(act, dict):
        return _refuse("no_activity_report", "box-agent has not reported activity", True)
    ts = act.get("ts")
    if _num(ts) and now - ts > ACTIVITY_MAX_AGE:
        return _refuse("no_activity_report", "the activity report is %.0f s old" % (now - ts), True)
    idle = act.get("user_idle_s")
    if not _num(idle) or idle < idle_floor:
        return _refuse("user_active", "user idle %s s, needs %d s"
                       % (("%.0f" % idle) if _num(idle) else "unknown", idle_floor), True)
    if act.get("inhibited"):
        return _refuse("inhibited", "a sleep inhibitor is held on the box", True)
    return None


def _ssh_open(timeout=1.0):
    """1 s TCP connect to the box's port 22 (is it really usable?)."""
    try:
        socket.create_connection((settings.BOX_IP, 22), timeout).close()
        return True
    except Exception:
        return False


def _text(x):
    return str(x)[:120] if x not in (None, "") else "?"


def _refused(action, who, why, ref, store, collector):
    """Store the refusal and build the 409."""
    code, detail, transient = ref
    store.add_event(time.time(), states.COMPUTE_REFUSED, collector.episodes.id,
                    {"action": action, "who": who, "why": why, "refused": code})
    return {"ok": False, "refused": code, "detail": detail, "transient": transient}, 409


def handle(action, body, collector, store):
    """Run one compute action. Returns (payload, http_status). Never raises
    on odd input: a missing body or no snapshot yet is a refusal, not a 500."""
    body = body if isinstance(body, dict) else {}
    who, why = _text(body.get("who")), _text(body.get("why"))
    snap = collector.snapshot()
    now = time.time()
    if action == "wake":
        if _box_state(snap) == "awake":
            return {"ok": True, "sent": False, "already": "awake"}, 200
        user = body.get("user") is True
        ref = can_wake(snap, hold.get_hold(), user)
        if ref:
            return _refused(action, who, why, ref, store, collector)
        ok, detail = control.magic_packet()
        if not ok:
            return {"ok": False, "refused": "send_failed", "detail": detail,
                    "transient": True}, 502
        if user:
            hold.clear_hold()     # only a person lifts a person's hold
        store.add_event(now, states.COMPUTE_WAKE, collector.episodes.id,
                        {"who": who, "why": why, "user": user})
        return {"ok": True, "sent": True}, 200
    if action == "sleep":
        ref = can_sleep(snap, settings.COMPUTE_IDLE_SEC, now)
        if ref:
            return _refused(action, who, why, ref, store, collector)
        # Intent first (the box may vanish within a second), and NO wake hold:
        # an idle sleep is planned, and a hold would stop the next lease.
        collector.cause.declare_intent(states.CAUSE_IDLE, now)
        ok, detail = control.box_hibernate(collector.box.base)
        if not ok:
            collector.cause.clear_intent()
            return {"ok": False, "refused": "hibernate_failed", "detail": detail,
                    "transient": True}, 502
        store.add_event(now, states.COMPUTE_SLEEP, collector.episodes.id,
                        {"who": who, "why": why})
        return {"ok": True}, 200
    return {"error": "unknown action", "action": action}, 404


def status(collector):
    """GET /api/compute/status: the box, and what each action would answer."""
    snap = collector.snapshot()
    state = _box_state(snap)
    ups = (snap or {}).get("ups") or {}
    w, s = can_wake(snap, hold.get_hold()), can_sleep(snap, settings.COMPUTE_IDLE_SEC)
    return {"box": state, "ssh": _ssh_open() if state == "awake" else False,
            "can_wake": w[0] if w else None, "can_sleep": s[0] if s else None,
            "hold": hold.get_hold() is not None,
            "charge": ups.get("charge"),
            "wake_gate": ((snap or {}).get("tunables") or {}).get("wake_charge_pct")}
