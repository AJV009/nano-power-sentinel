"""Owner controls: POST /box/wake {minutes, what?} and POST /box/sleep {confirm, force?}."""

from .leases import check_minutes

HOLDING = ("waiting", "waking", "ready", "queued", "paused")


def holders(app):
    """Leases that are keeping the box (or want it): active, queued or paused."""
    marks = ",".join("?" * len(HOLDING))
    return app.store.rows("SELECT id, who, what, state FROM lease WHERE state IN (%s) ORDER BY asked" % marks,
                          HOLDING)


def wake(app, body, now):
    """A `user: true` lease from the dashboard: wakes the box (if asleep) and keeps it up."""
    minutes = check_minutes(body.get("minutes"))
    what = str(body.get("what") or "wake from the dashboard")[:120]
    excl = app.store.rows("SELECT who FROM lease WHERE exclusive=1 AND state IN ('waiting','waking','ready')")
    if excl:   # an owner-priority lease queued behind it would make the scheduler pause that job
        return 409, {"error": "%s holds the box exclusively; it stays up until that lease ends" % excl[0]["who"],
                     "code": "exclusive_held"}
    lease = app.leases.create("owner (dashboard)", what, minutes, now, "owner", True)
    return 200, lease


def sleep(app, body, now):
    """Human hibernate through the Jetson. Needs confirm; refused while leases are held unless force."""
    if body.get("confirm") is not True:
        raise ValueError("confirm must be true")
    held = holders(app)
    if held and body.get("force") is not True:
        return 409, {"error": "%d lease(s) are holding the box" % len(held), "code": "leases_active",
                     "leases": held}
    res = app.jetson.human_sleep()
    app.store.log(now, "owner_sleep", "owner (dashboard)",
                  ("forced, %d lease(s) held: " % len(held) if held else "") +
                  ("ok" if res.get("ok") else "refused: %s" % (res.get("detail") or res.get("refused"))))
    if not res.get("ok"):
        return 502, {"error": res.get("detail") or res.get("refused") or "the Jetson refused",
                     "code": res.get("refused") or "refused"}
    return 200, {"ok": True, "detail": res.get("detail")}


def route(app, method, parts, query, body, now):
    """Broker route callable for /box/*."""
    if method != "POST" or len(parts) != 2 or parts[0] != "box":
        return None
    if parts[1] == "wake":
        return wake(app, body(), now)
    if parts[1] == "sleep":
        return sleep(app, body(), now)
    return None


