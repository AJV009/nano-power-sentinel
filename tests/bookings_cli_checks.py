"""CLI checks for the booking commands (and the --at parser); called by tests/test_bookings.py."""

import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bookings_rig import IST, M, rig   # noqa: E402
from broker_fakes import BROKER, ROOT, check   # noqa: E402

sys.path.insert(0, os.path.join(BROKER, "client"))
from w7900_cli.whenparse import parse_when   # noqa: E402


def cli_tests(jet, hub):
    app, url, clock = rig(jet, hub, now=time.time(), real=True)
    home = tempfile.mkdtemp()
    env = dict(os.environ, HOME=home, W7900_BROKER=url)
    cli = os.path.join(BROKER, "client", "w7900")
    built = os.path.join(home, "w7900-single")
    subprocess.run(["bash", os.path.join(ROOT, "scripts", "install-w7900-cli.sh")],
                   env=dict(env, W7900_BUILD_ONLY=built), check=True)

    def w(*args, exe=None):
        cmd = [exe] if exe else [sys.executable, cli]
        r = subprocess.run(cmd + list(args), env=env, capture_output=True, text=True, timeout=20)
        return r.returncode, r.stdout, r.stderr

    def local(ts):
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))

    wed = datetime.fromtimestamp(time.time(), IST).replace(hour=10, minute=0, second=0, microsecond=0)
    wed += timedelta(days=(2 - wed.weekday()) % 7 or 7)
    rc, out, err = w("book", "--at", local(wed.timestamp()), "--for", "2h", "--why", "cli", "--who", "tester", "--priority", "high", "--exclusive")
    bid = out.split()[1].rstrip(":") if out.startswith("booked") else ""
    check("book: exit 0, prints 'booked <id>'", (rc, out.startswith("booked ")), (0, True))
    row = app.bookings.get(bid)
    check("book: stored with start, 120 min, priority, exclusive", (row["start"], row["minutes"], row["priority"], row["exclusive"]), (wed.timestamp(), 120, "high", 1))
    rc, out, _ = w("bookings", "--days", "30")
    check("bookings: table has the id and the blocked Saturday", (rc, bid in out, "blocked" in out), (0, True, True))
    rc, out, _ = w("bookings", "--json")
    check("bookings --json parses", (rc, "bookings" in json.loads(out)), (0, True))
    rc, out, _ = w("book", "--at", local(wed.timestamp() + 30 * M), "--for", "1h", "--who", "other", "--exclusive")
    check("clash: exit 2, reason and next free time printed", (rc, "refused:" in out, "next free:" in out), (2, True, True))
    sat = wed + timedelta(days=(5 - wed.weekday()) % 7)
    rc, out, _ = w("book", "--at", local(sat.timestamp()), "--for", "30m", "--why", "x")
    check("Saturday: exit 2, 'Saturday' and a next free time", (rc, "Saturday" in out, "next free:" in out), (2, True, True))
    rc, out, _ = w("book", "--at", local(wed.timestamp() + 86400), "--for", "1h", "--repeat", "weekly", "--json")
    check("book --repeat weekly --json", (rc, json.loads(out)["repeat"]), (0, "weekly"))
    rc, out, err = w("book", "--at", "whenever")
    check("bad --at: nonzero and says so", (rc != 0, "bad time" in err), (True, True))
    rc, out, _ = w("bookings", exe=built)
    check("the single-file build runs (zipapp)", (rc, bid in out), (0, True))
    rc, out, _ = w("unbook", bid, exe=built)
    check("unbook: exit 0", (rc, app.bookings.get(bid)["state"]), (0, "cancelled"))
    rc, out, err = w("unbook", "nope")
    check("unbook unknown: exit 2", (rc, "no such booking" in err), (2, True))
    rc, out, _ = w("status")
    check("old command still works: status", (rc, "box:" in out), (0, True))
    srv_down = subprocess.run([sys.executable, cli, "bookings"], env=dict(env, W7900_BROKER="http://127.0.0.1:1"), capture_output=True, text=True)
    check("bookings with broker down: exit 4", srv_down.returncode, 4)


def when_tests():
    now = datetime(2026, 12, 9, 10, 30)          # a Wednesday, local naive
    t = lambda s: datetime.fromtimestamp(parse_when(s, now.timestamp()))     # noqa: E731
    check("HH:MM later today", t("14:00"), datetime(2026, 12, 9, 14, 0))
    check("HH:MM already past -> tomorrow", t("09:00"), datetime(2026, 12, 10, 9, 0))
    check("today HH:MM", t("today 23:15"), datetime(2026, 12, 9, 23, 15))
    check("tomorrow HH:MM", t("tomorrow 6:05"), datetime(2026, 12, 10, 6, 5))
    check("weekday name ahead", t("mon 09:00"), datetime(2026, 12, 14, 9, 0))
    check("same weekday, later time -> today", t("wed 18:00"), datetime(2026, 12, 9, 18, 0))
    check("same weekday, past time -> next week", t("wed 08:00"), datetime(2026, 12, 16, 8, 0))
    check("long weekday names work", t("Friday 07:00"), datetime(2026, 12, 11, 7, 0))
    check("YYYY-MM-DD HH:MM", t("2027-01-02 21:45"), datetime(2027, 1, 2, 21, 45))
    check("+90m", parse_when("+90m", 1000.0), 1000.0 + 5400)
    check("+2h", parse_when("+2h", 1000.0), 1000.0 + 7200)
    check("+1h30m", parse_when("+1h30m", 1000.0), 1000.0 + 5400)
    for bad in ("25:00", "10:75", "2026-13-01 10:00", "someday 10:00", "10", ""):
        try:
            parse_when(bad, now.timestamp())
            got = "accepted"
        except SystemExit:
            got = "rejected"
        check("rejects %r" % bad, got, "rejected")



