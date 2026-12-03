"""Is anybody using this machine?  Answers the broker's idle question.

Safe direction is always "not idle": whatever cannot be measured is None, and
user_idle_s is None whenever input or a counted session cannot be measured.
The one exception is "no tty/ssh sessions at all": that is "no one there"
(tty_idle_s None, no error) and user_idle_s comes from input alone.
"""

import json
import os
import re
import subprocess
import threading
import time

from . import inputwatch, sysfs

GRAPHICAL = ("x11", "wayland", "mir")
LIVE_STATES = ("active", "online")
CACHE_S = 5.0     # the jetson polls every 5 s; do not spawn loginctl more often
_WATCH = inputwatch.InputWatch()
_GPU = None
_CACHE = {"at": 0.0, "value": None}
_LOCK = threading.Lock()
_INHIBIT_ROW = re.compile(
    r"^(.*?)\s+(\d+)\s+(\S+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(.*?)\s+(block|delay)\S*\s*$")


def start(gpu=None):
    """Start the input watcher; gpu is the dict from gpu.discover()."""
    global _GPU
    _GPU = gpu
    _WATCH.start()


def _out(run, cmd):
    """stdout of a command, or raise; python 3.6 safe (no capture_output)."""
    res = run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
              universal_newlines=True, timeout=4)
    if res.returncode != 0:
        raise RuntimeError("%s exit %s" % (cmd[0], res.returncode))
    return res.stdout


def parse_show(text):
    """KEY=VALUE lines from `loginctl show-session` into a dict."""
    out = {}
    for line in text.splitlines():
        if "=" in line:
            key, val = line.split("=", 1)
            out[key.strip()] = val.strip()
    return out


def parse_inhibitors(text):
    """Text table of `systemd-inhibit --list` into [{what: [...], mode}]."""
    rows = []
    for line in text.splitlines():
        m = _INHIBIT_ROW.match(line.strip())
        if m:
            rows.append({"who": m.group(1), "what": m.group(6).split(":"),
                         "mode": m.group(8)})
    return rows


def _inhibited(run):
    """True when a `block` inhibitor covers sleep; a `delay` one never counts."""
    try:
        rows = [{"what": str(r.get("what", "")).split(":"), "mode": r.get("mode")}
                for r in json.loads(_out(run, ["systemd-inhibit", "--list", "--json=short"]))]
    except Exception:
        rows = parse_inhibitors(_out(run, ["systemd-inhibit", "--list", "--no-legend"]))
    return any(r["mode"] == "block" and "sleep" in r["what"] for r in rows)


def _sessions(run, now, dev, input_idle):
    """Counted sessions and tty_idle_s; tty_idle_s None = no tty sessions or failed."""
    ids = [ln.split()[0] for ln in
           _out(run, ["loginctl", "list-sessions", "--no-legend"]).splitlines() if ln.split()]
    sessions, tty_idles, unmeasured = [], [], []
    for sid in ids:
        info = parse_show(_out(run, ["loginctl", "show-session", sid, "-p", "Id", "-p", "Name",
                                     "-p", "Type", "-p", "Class", "-p", "Remote", "-p", "TTY",
                                     "-p", "State", "-p", "IdleHint", "-p", "IdleSinceHint"]))
        if info.get("Class") != "user" or info.get("State") not in LIVE_STATES:
            continue
        stype, tty = info.get("Type", ""), info.get("TTY") or None
        idle = None
        if stype in GRAPHICAL:
            idle = input_idle
        elif tty:
            try:
                idle = max(0.0, now - os.stat(os.path.join(dev, tty)).st_atime)
                tty_idles.append(idle)
            except OSError:
                unmeasured.append("session %s: cannot stat %s" % (sid, tty))
        else:
            unmeasured.append("session %s: no tty to measure" % sid)
        sessions.append({"id": sid, "user": info.get("Name"), "type": stype,
                         "remote": info.get("Remote") == "yes", "tty": tty,
                         "idle_s": None if idle is None else round(idle, 1)})
    return sessions, (round(min(tty_idles), 1) if tty_idles else None), unmeasured


def _gpu_procs(proc, dev):
    """Processes holding /dev/kfd open; unreadable pids (other users) are skipped."""
    kfd, out = os.path.join(dev, "kfd"), []
    for pid in sorted((p for p in os.listdir(proc) if p.isdigit()), key=int):
        try:
            fds = os.listdir(os.path.join(proc, pid, "fd"))
        except OSError:
            continue
        for fd in fds:
            try:
                if os.readlink(os.path.join(proc, pid, "fd", fd)) == kfd:
                    out.append({"pid": int(pid), "comm": sysfs.read(
                        os.path.join(proc, pid, "comm")) or "?"})
                    break
            except OSError:
                continue
    return out


def _load(proc):
    parts = open(os.path.join(proc, "loadavg")).read().split()
    return float(parts[0]), float(parts[2])


def block(now=None, run=subprocess.run, proc="/proc", dev="/dev", watch=None):
    """Build the activity object (uncached); every probe fails to None + errors."""
    now = time.time() if now is None else now
    watch = watch or _WATCH
    errors = []
    inp = watch.idle_s(now)
    if inp is None:
        errors.append("input: no readable input device" + (
            " (%s)" % "; ".join(watch.problems[:3]) if watch.problems else ""))
    out = {"ts": now, "input_idle_s": None if inp is None else round(inp, 1),
           "input_devices": watch.devices(), "sessions": [], "tty_idle_s": None,
           "load1": None, "load15": None, "gpu_busy_pct": None, "gpu_procs": None,
           "inhibited": None}
    tty_ok = True
    try:
        out["sessions"], out["tty_idle_s"], bad = _sessions(run, now, dev, inp)
        errors.extend(bad)
        tty_ok = not bad
    except Exception as exc:
        errors.append("sessions: %s" % exc)
        tty_ok = False
    try:
        out["load1"], out["load15"] = _load(proc)
    except Exception as exc:
        errors.append("loadavg: %s" % exc)
    try:
        out["gpu_procs"] = _gpu_procs(proc, dev)
    except Exception as exc:
        errors.append("gpu_procs: %s" % exc)
    if _GPU:
        out["gpu_busy_pct"] = sysfs.as_int(os.path.join(_GPU["dev"], "gpu_busy_percent"))
        # An unused W7900 powers itself down (runtime suspend) and its busy
        # file then answers EBUSY. Asleep is 0 % busy, not "unknown" -- seen
        # live 2026-12-03, where it blocked every idle decision.
        if (out["gpu_busy_pct"] is None and sysfs.read(
                os.path.join(_GPU["dev"], "power", "runtime_status")) == "suspended"):
            out["gpu_busy_pct"] = 0
    if out["gpu_busy_pct"] is None:
        errors.append("gpu_busy_pct: unreadable" if _GPU else "gpu_busy_pct: no gpu discovered")
    try:
        out["inhibited"] = _inhibited(run)
    except Exception as exc:
        errors.append("inhibit: %s" % exc)
    seen = [v for v in (inp, out["tty_idle_s"]) if v is not None]
    out["user_idle_s"] = round(min(seen), 1) if inp is not None and tty_ok else None
    out["errors"] = errors
    return out


def get():
    """block(), cached for CACHE_S so polling never spawns loginctl too often."""
    with _LOCK:
        if time.time() - _CACHE["at"] >= CACHE_S or _CACHE["value"] is None:
            _CACHE["value"] = block()
            _CACHE["at"] = time.time()
        return _CACHE["value"]
