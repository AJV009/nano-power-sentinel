"""Lease commands: up, release, renew, idle, status, run."""

import json, os, signal, subprocess, sys, time  # noqa: E401

from .core import (OK, REFUSED, WAITING, UNREACHABLE, Unreachable, call, minutes, cache_file, remember,  # noqa: F401
                   last_id, default_who, hhmm, line, fail)


def acquire(args, say):
    """Create a lease and wait for it. Returns (exit_code, lease dict or None)."""
    body = {"who": args.who or default_who(), "what": args.why or "", "minutes": minutes(args.for_),
            "user": bool(args.user)}
    if getattr(args, "exclusive", False):
        body["exclusive"] = True       # nobody else gets the box meanwhile; may be queued
    if getattr(args, "priority", None):
        body["priority"] = args.priority
    code, lease = call("POST", "/leases", body)
    if code != 200:
        say("refused: %s" % lease.get("error", "HTTP %s" % code))
        return REFUSED, None
    remember(lease["id"])
    deadline = time.time() + (0 if args.no_wait else minutes(args.wait) * 60)
    poll = float(os.environ.get("W7900_POLL", "2"))
    seen = None
    while True:
        mark = (lease["state"], lease.get("reason"))
        if mark != seen:
            seen = mark
            if lease["state"] not in ("ready", "refused"):
                say(line(lease))
        if lease["state"] == "ready":
            say("ready %s" % lease["id"])
            return OK, lease
        if lease["state"] in ("refused", "ended"):
            say("refused: %s" % (lease.get("reason") or lease.get("how") or "lease ended"))
            return REFUSED, lease
        if time.time() >= deadline:
            say("still waiting; lease %s stays queued (release it with: w7900 release %s)"
                % (lease["id"], lease["id"]))
            return WAITING, lease
        time.sleep(poll)
        code, lease = call("GET", "/leases/%s" % lease["id"])
        if code != 200:
            say("broker: %s" % lease.get("error", "HTTP %s" % code))
            return REFUSED, None


def cmd_up(args):
    rc, lease = acquire(args, (lambda t: print(t, file=sys.stderr)) if args.json else print)
    if args.json:
        print(json.dumps(dict(lease or {}, exit=rc)))
    return rc


def release_id(lease_id):
    code, out = call("DELETE", "/leases/%s" % lease_id)
    if code == 200:
        try:
            if open(cache_file()).read().strip() == lease_id:
                os.remove(cache_file())
        except OSError:
            pass
    return code, out


def cmd_release(args):
    lease_id = last_id(args.id)
    code, out = release_id(lease_id)
    if code != 200:
        return fail(out, code)
    print("released %s" % lease_id)
    return OK


def cmd_renew(args):
    lease_id = last_id(args.id)
    code, out = call("POST", "/leases/%s/renew" % lease_id, {"minutes": minutes(args.for_)})
    if code != 200:
        return fail(out, code)
    print("renewed %s until %s" % (lease_id, hhmm(out["until"])))
    return OK


def cmd_idle(args):
    code, out = call("POST", "/idle", {"mode": args.mode})
    print("idle sleep: %s" % out["mode"]) if code == 200 else fail(out, code)
    return OK if code == 200 else REFUSED


def cmd_status(args):
    code, st = call("GET", "/status")
    if args.json:
        print(json.dumps(st))
        return OK
    box, ups, idle = st.get("box") or {}, st.get("ups") or {}, st.get("idle") or {}
    print("box:   %s%s" % (box.get("box", "?"), " (ssh up)" if box.get("ssh") else ""))
    if ups or box.get("charge") is not None:
        charge = ups.get("charge", box.get("charge"))
        print("UPS:   %s%% %s, wake gate %s%%" % (charge, "ON BATTERY" if ups.get("on_battery") else "on mains",
                                                  box.get("wake_gate", "?")))
    print("leases:" + ("" if st.get("leases") else " none"))
    for x in st.get("leases", []):
        print("  %s  %s  %s  until %s  %s" % (x["id"], x["who"], line(x), hhmm(x["until"]), x.get("what", "")))
    left = idle.get("minutes_left")
    print("idle:  mode %s, %s" % (idle.get("mode"), "quiet, %s min to go" % left if left is not None
                                  else "not quiet yet" if idle.get("blockers") else "quiet, timer starts at the next check"))
    for b in idle.get("blockers", []):
        print("  - %s" % b)
    print("log:")
    for r in reversed(st.get("log", [])[:10]):
        print("  %s  %-14s %s %s" % (time.strftime("%m-%d %H:%M", time.localtime(r["ts"])), r["kind"],
                                     r.get("who") or "", r.get("detail") or ""))
    return OK


def cmd_run(args):
    if not args.cmd:
        return fail({"error": "run needs a command after --"}, 0)
    state = {"id": None, "child": None}

    def on_signal(signum, _frame):
        if state["child"] is not None:
            state["child"].terminate()   # the finally block below releases once it exits
        else:
            raise SystemExit(128 + signum)

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, on_signal)
    try:
        rc, lease = acquire(args, lambda t: print(t, file=sys.stderr))
        state["id"] = (lease or {}).get("id")
        if rc != OK:
            return rc
        state["child"] = subprocess.Popen(args.cmd)
        code = state["child"].wait()
        return 128 - code if code < 0 else code
    finally:
        if state["id"]:
            try:
                release_id(state["id"])
            except Unreachable:
                print("w7900: could not release %s; it expires by itself" % state["id"], file=sys.stderr)
