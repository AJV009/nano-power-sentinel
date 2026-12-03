"""w7900: ask the compute broker for the W7900 GPU box. Self-contained, stdlib, Python 3.8+.

  w7900 up --for 2h --why "train" [--wait 20m | --no-wait] [--user] [--who X] [--json]
  w7900 release [id] | renew --for 1h [id] | status | idle on|off|dry
  w7900 run --for 2h --why "job" -- cmd args...
  w7900 book --at "tomorrow 09:00" --for 2h --why "train" [--repeat daily|weekdays|weekly]
             [--priority low|normal|high|owner] [--exclusive] [--who X] [--json]
  w7900 bookings [--json] | unbook <id>
  (book --at: HH:MM, today HH:MM, tomorrow HH:MM, mon..sun HH:MM, YYYY-MM-DD HH:MM, +90m, +2h; local time)

Broker URL: $W7900_BROKER, else the first line of ~/.config/w7900/broker.
Exit codes: 0 ready/ok, 2 refused, 3 still waiting at the --wait limit, 4 broker unreachable."""

import argparse, sys  # noqa: E401

from . import book_cmds
from .core import Unreachable, UNREACHABLE
from .lease_cmds import cmd_up, cmd_release, cmd_renew, cmd_status, cmd_run, cmd_idle


def build_parser():
    p = argparse.ArgumentParser(prog="w7900", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)

    def lease_args(s):
        s.add_argument("--for", dest="for_", default="1h", help="how long you need it (90m, 2h, 1h30m)")
        s.add_argument("--why", default="", help="what for, shown in the log")
        s.add_argument("--who", default=None, help="default user@hostname")
        s.add_argument("--user", action="store_true", help="a human asks: also lifts the wake hold")
        s.add_argument("--exclusive", action="store_true", help="alone on the box; waits in the queue if busy")
        s.add_argument("--priority", choices=["low", "normal", "high", "owner"], default=None)
        g = s.add_mutually_exclusive_group()
        g.add_argument("--wait", default="20m", help="how long to wait for ready (default 20m)")
        g.add_argument("--no-wait", action="store_true", help="return at once with the state")
        s.add_argument("--json", action="store_true", help="machine-friendly output")

    s = sub.add_parser("up", help="ask for the box and wait until it is ready")
    lease_args(s)
    s.set_defaults(fn=cmd_up)
    s = sub.add_parser("release", help="give the box back")
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=cmd_release)
    s = sub.add_parser("renew", help="extend a lease")
    s.add_argument("id", nargs="?")
    s.add_argument("--for", dest="for_", required=True)
    s.set_defaults(fn=cmd_renew)
    s = sub.add_parser("status", help="box, UPS, leases, idle timer, recent log")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("run", help="lease around one command: w7900 run --for 2h -- cmd")
    lease_args(s)
    s.add_argument("cmd", nargs=argparse.REMAINDER, help="-- command ...")
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("idle", help="set the idle-sleep mode")
    s.add_argument("mode", choices=["on", "off", "dry"])
    s.set_defaults(fn=cmd_idle)
    book_cmds.add_parsers(sub)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if getattr(args, "cmd", None) and args.cmd[:1] == ["--"]:
        args.cmd = args.cmd[1:]
    try:
        return args.fn(args)
    except Unreachable as exc:
        print("w7900: %s" % exc, file=sys.stderr)
        return UNREACHABLE


if __name__ == "__main__":
    sys.exit(main())

