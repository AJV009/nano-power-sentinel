"""Booking commands: book, bookings, unbook."""

import json
import time

from .core import OK, REFUSED, call, default_who, fail, hhmm, minutes
from .whenparse import parse_when


def stamp(ts):
    """Epoch -> 'Mon 2026-12-07 09:00' in local time."""
    return time.strftime("%a %Y-%m-%d ", time.localtime(ts)) + hhmm(ts)


def cmd_book(args):
    start = parse_when(args.at)
    body = {"who": args.who or default_who(), "what": args.why or "", "start": start,
            "minutes": minutes(args.for_), "priority": args.priority, "repeat": args.repeat or "",
            "exclusive": bool(args.exclusive)}
    code, out = call("POST", "/bookings", body)
    if args.json:
        print(json.dumps(dict(out, exit=OK if code == 200 else REFUSED)))
        return OK if code == 200 else REFUSED
    if code == 409:
        print("refused: %s" % out.get("error"))
        if out.get("next_free"):
            print("next free: %s" % stamp(out["next_free"]))
        return REFUSED
    if code != 200:
        return fail(out, code)
    print("booked %s: %s for %d min%s" % (out["id"], stamp(out["start"]), out["minutes"],
                                          ", " + out["repeat"] if out["repeat"] else ""))
    return OK


def cmd_bookings(args):
    path = "/bookings" + ("?to=%d" % (time.time() + args.days * 86400) if args.days else "")
    code, out = call("GET", path)
    if code != 200:
        return fail(out, code)
    if args.json:
        print(json.dumps(out))
        return OK
    print("bookings:" + ("" if out["bookings"] else " none"))
    for b in out["bookings"]:
        print("  %s  %s-%s  %-6s %-10s %s  %s%s" % (b["id"], stamp(b["start"]), hhmm(b["end"]), b["state"], b["who"],
              b["what"], b["priority"], " exclusive" if b["exclusive"] else ""))
    for x in out["blocked"]:
        print("  blocked  %s  %s" % (stamp(x["start"]), x["label"]))
    return OK


def cmd_unbook(args):
    code, out = call("DELETE", "/bookings/%s" % args.id)
    if code != 200:
        return fail(out, code)
    print("cancelled %s" % args.id)
    return OK


def add_parsers(sub):
    """Register the three subcommands on the CLI's subparsers."""
    s = sub.add_parser("book", help="book the box for a time: w7900 book --at 'tomorrow 09:00' --for 2h")
    s.add_argument("--at", required=True, help="HH:MM, today/tomorrow/mon..sun HH:MM, YYYY-MM-DD HH:MM, +90m")
    s.add_argument("--for", dest="for_", default="1h", help="how long (90m, 2h, 1h30m)")
    s.add_argument("--why", default="", help="what for")
    s.add_argument("--who", default=None, help="default user@hostname")
    s.add_argument("--repeat", choices=["daily", "weekdays", "weekly"], default=None)
    s.add_argument("--priority", choices=["low", "normal", "high", "owner"], default="normal")
    s.add_argument("--exclusive", action="store_true", help="nobody else shares the box in this slot")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_book)
    s = sub.add_parser("bookings", help="upcoming bookings and blocked Saturdays")
    s.add_argument("--days", type=int, default=0, help="look ahead this many days (default 7)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_bookings)
    s = sub.add_parser("unbook", help="cancel a booking (a repeating one: the whole series)")
    s.add_argument("id")
    s.set_defaults(fn=cmd_unbook)
