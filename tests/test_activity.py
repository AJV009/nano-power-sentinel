#!/usr/bin/env python3
"""box-agent /activity: parsing, the min rule, null propagation, input watcher.

Fixture text is real loginctl / systemd-inhibit output from an Arch + systemd
machine.  Usage: python3 tests/test_activity.py"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "box-agent"))

from box_agent import activity as A, inputwatch as IW   # noqa: E402

FAILS = []
NOW = 1_000_000.0


def check(name, got, want):
    ok = got == want
    print("  %s  %-62s -> %s" % ("PASS" if ok else "FAIL", name, got if ok else "%r (want %r)" % (got, want)))
    if not ok:
        FAILS.append(name)


LIST = ("1 1000 owner -     676  manager -    no -\n"
        "3 1000 owner seat0 1607 user    tty1 no -\n"
        "4 1000 owner -     3383 user    -    no -\n")


def show(**kw):
    d = dict(Id="3", Name="owner", TTY="", Remote="no", Type="wayland", Class="user",
             State="active", IdleHint="no", IdleSinceHint="0")
    d.update(kw)
    return "\n".join("%s=%s" % kv for kv in d.items()) + "\n"


TABLE = (
    "NetworkManager 0    root    625     NetworkManager  sleep    NetworkManager needs to turn off networks   delay\n"
    "Brave Browser  1000 owner 3974306 brave           shutdown Saving browser state                        delay\n"
    "PowerDevil     1000 owner 1756    org_kde_powerde handle-power-key:handle-suspend-key:handle-hibernate-key:handle-lid-switch KDE handles power events block\n")


class Res(object):
    def __init__(self, out="", rc=0):
        self.stdout, self.returncode = out, rc


def fake_run(sessions, inhibit=("json", None)):
    """sessions: {id: show-text}; inhibit: (kind, rows/text)."""
    def run(cmd, **kw):
        if cmd[0] == "loginctl" and cmd[1] == "list-sessions":
            return Res("".join("%s 1000 u - 1 user - no -\n" % i for i in sessions))
        if cmd[0] == "loginctl":
            return Res(sessions[cmd[2]])
        if "--json=short" in cmd:
            if inhibit[0] != "json":
                return Res("", 1)
            return Res(json.dumps(inhibit[1]))
        return Res(TABLE if inhibit[1] is None else inhibit[1])
    return run


class Watch(object):
    def __init__(self, idle, n=1, problems=()):
        self._i, self._n, self.problems = idle, n, list(problems)
    def idle_s(self, now): return self._i
    def devices(self): return self._n


def tree(tty_age=None):
    """Temp proc + dev trees; a pts/3 node whose atime is tty_age s before NOW."""
    root = tempfile.mkdtemp()
    proc, dev = os.path.join(root, "proc"), os.path.join(root, "dev")
    os.makedirs(os.path.join(dev, "pts"))
    os.makedirs(proc)
    open(os.path.join(proc, "loadavg"), "w").write("0.20 0.15 0.10 1/300 999\n")
    open(os.path.join(dev, "kfd"), "w").close()
    for pid, comm in (("111", "python"), ("222", "bash")):
        os.makedirs(os.path.join(proc, pid, "fd"))
        open(os.path.join(proc, pid, "comm"), "w").write(comm + "\n")
    os.symlink(os.path.join(dev, "kfd"), os.path.join(proc, "111", "fd", "5"))
    os.symlink("/dev/null", os.path.join(proc, "222", "fd", "0"))
    os.makedirs(os.path.join(proc, "333"))          # fd dir missing: unreadable pid
    if tty_age is not None:
        p = os.path.join(dev, "pts", "3")
        open(p, "w").close()
        os.utime(p, (NOW - tty_age, NOW - tty_age))
    return proc, dev


def blk(sessions, watch, tty_age=None, **kw):
    proc, dev = tree(tty_age)
    return A.block(NOW, fake_run(sessions, **kw), proc, dev, watch)


print("parsing")
check("show-session parse", A.parse_show(show())["Type"], "wayland")
rows = A.parse_inhibitors(TABLE)
check("text table: 3 rows, modes", [r["mode"] for r in rows], ["delay", "delay", "block"])
check("text table: spaces in WHO", rows[1]["who"], "Brave Browser")
check("text table: WHAT split on colon", rows[2]["what"][0], "handle-power-key")

print("sessions")
S3 = show()
r = blk({"1": show(Id="1", Class="manager"), "3": S3,
         "4": show(Id="4", Type="tty", Remote="yes", State="closing")}, Watch(12.3))
check("only the active user session counts", [s["id"] for s in r["sessions"]], ["3"])
check("graphical idle = input idle", r["sessions"][0]["idle_s"], 12.3)
check("no tty sessions: tty_idle_s null, no error", (r["tty_idle_s"], r["errors"] and [e for e in r["errors"] if "session" in e or "loginctl" in e]), (None, []))
check("no tty sessions: user_idle_s from input", r["user_idle_s"], 12.3)
check("greeter class does not count", [s["id"] for s in blk({"9": show(Id="9", Class="greeter")}, Watch(5.0))["sessions"]], [])
check("closing does not count", blk({"4": show(Id="4", State="closing")}, Watch(5.0))["sessions"], [])
check("online counts", len(blk({"4": show(Id="4", State="online")}, Watch(5.0))["sessions"]), 1)

print("min rule and null propagation")
ssh = show(Id="7", Type="tty", Remote="yes", TTY="pts/3")
r = blk({"3": S3, "7": ssh}, Watch(12.3), tty_age=900)
check("ssh session idle from tty atime", [s["idle_s"] for s in r["sessions"]], [12.3, 900.0])
check("tty_idle_s = 900", r["tty_idle_s"], 900.0)
check("user_idle_s = min(input 12.3, tty 900)", r["user_idle_s"], 12.3)
r = blk({"7": ssh}, Watch(2000.0), tty_age=30)
check("min picks the busier tty (30)", r["user_idle_s"], 30.0)
r = blk({"7": ssh}, Watch(None, 0, ["event3: Permission denied"]), tty_age=30)
check("input unmeasurable -> user_idle_s null", r["user_idle_s"], None)
check("input null reported in errors", "Permission denied" in " ".join(r["errors"]), True)
check("input_idle_s null, devices 0", (r["input_idle_s"], r["input_devices"]), (None, 0))
r = blk({"7": ssh}, Watch(50.0))     # pts/3 node does not exist
check("tty stat failure -> user_idle_s null + error", (r["user_idle_s"], any("pts/3" in e for e in r["errors"])), (None, True))
r = blk({"8": show(Id="8", Type="tty", Remote="yes", TTY="")}, Watch(50.0))
check("ssh without a tty is unknown, not idle", (r["user_idle_s"], r["tty_idle_s"]), (None, None))


def boom(cmd, **kw):
    raise OSError("no loginctl")
proc, dev = tree()
r = A.block(NOW, boom, proc, dev, Watch(40.0))
check("loginctl missing never raises; user_idle_s null", (r["user_idle_s"], r["inhibited"]), (None, None))
check("loginctl failure in errors", any(e.startswith("sessions:") for e in r["errors"]), True)

print("inhibitors")
check("delay inhibitor does not count (json)", blk({}, Watch(1.0), inhibit=("json", [
    {"what": "sleep", "mode": "delay"}, {"what": "shutdown", "mode": "block"}]))["inhibited"], False)
check("block sleep counts (json)", blk({}, Watch(1.0), inhibit=("json", [
    {"what": "idle:sleep", "mode": "block"}]))["inhibited"], True)
check("block of other things does not count (text table)", blk({}, Watch(1.0), inhibit=("text", None))["inhibited"], False)
check("block sleep counts (text fallback)", blk({}, Watch(1.0), inhibit=("text",
    "Me  1000 u 5 x sleep why block\n"))["inhibited"], True)

print("load and gpu procs")
r = blk({}, Watch(1.0))
check("load1/load15", (r["load1"], r["load15"]), (0.2, 0.1))
check("kfd holder found, others and unreadable skipped", r["gpu_procs"], [{"pid": 111, "comm": "python"}])
check("no gpu discovered -> busy null + error", (r["gpu_busy_pct"], "gpu_busy_pct: no gpu discovered" in r["errors"]), (None, True))
gd = tempfile.mkdtemp()
open(os.path.join(gd, "gpu_busy_percent"), "w").write("37\n")
A._GPU = {"dev": gd}
check("gpu busy from discovered device", blk({}, Watch(1.0))["gpu_busy_pct"], 37)
os.remove(os.path.join(gd, "gpu_busy_percent"))       # a powered-down card: the file answers EBUSY
check("unreadable and not suspended -> null", blk({}, Watch(1.0))["gpu_busy_pct"], None)
os.makedirs(os.path.join(gd, "power"))
open(os.path.join(gd, "power", "runtime_status"), "w").write("suspended\n")
r = blk({}, Watch(1.0))
check("runtime-suspended card is 0 % busy, no error", (r["gpu_busy_pct"], r["errors"]), (0, []))
A._GPU = None

print("input watcher")
root, sysd = tempfile.mkdtemp(), tempfile.mkdtemp()


def device(name, key="0", rel="0", fifo=True):
    caps = os.path.join(sysd, name, "device", "capabilities")
    os.makedirs(caps)
    open(os.path.join(caps, "key"), "w").write(key + "\n")
    open(os.path.join(caps, "rel"), "w").write(rel + "\n")
    p = os.path.join(root, name)
    os.mkfifo(p)
    return p, os.open(p, os.O_RDWR | os.O_NONBLOCK)     # writer end held open


p0, w0 = device("event0", key="100000 0 0")
p1, w1 = device("event1", rel="903")
device("event2")                                         # no keys, no rel: ignored
w = IW.InputWatch(root, sysd)
check("idle None before any device is open", w.idle_s(NOW), None)
w.start()
time.sleep(0.3)
check("two key/rel devices opened, third ignored", w.devices(), 2)
time.sleep(1.2)
check("idle grows with no input", w.idle_s(time.time()) >= 1.0, True)
os.write(w0, b"x" * 24)
time.sleep(0.3)
check("write to a fake device resets idle", w.idle_s(time.time()) < 0.6, True)
os.close(w1)                                             # device 'vanishes' (EOF)
time.sleep(1.3)
check("vanished device dropped", w.devices(), 1)
os.write(w0, b"y" * 24)
time.sleep(0.3)
check("watcher alive after a device vanished", w.idle_s(time.time()) < 0.6, True)
os.close(w0)
time.sleep(1.3)
check("all devices gone -> idle None", (w.devices(), w.idle_s(time.time())), (0, None))
w2 = IW.InputWatch(os.path.join(root, "missing"), sysd)
w2.scan()
check("missing /dev/input is quietly empty", (w2.devices(), w2.idle_s(NOW)), (0, None))

print("\n%s" % ("ALL PASS" if not FAILS else "FAILED: %d" % len(FAILS)))
sys.exit(1 if FAILS else 0)
