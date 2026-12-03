"""Pure rules the Claude scheduler can never bend. check() filters a decision down to what is allowed."""

RANK = {"owner": 3, "high": 2, "normal": 1, "low": 0}
LIVE = ("waiting", "waking", "ready")


def rank(priority):
    """Higher number = more important; an unknown priority counts as normal."""
    return RANK.get(priority, 1)


def blockers(lease, holders):
    """The holders (waiting/waking/ready leases other than `lease`) that stop it from starting:
    an exclusive lease waits for everyone, any lease waits for an exclusive holder."""
    if lease.get("exclusive"):
        return list(holders)
    return [h for h in holders if h.get("exclusive")]


def _ids(value):
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


def pause_problem(lease, queued, holders, cfg):
    """Why this lease may not be paused (a string), or None when it may."""
    if lease["state"] != "ready":
        return "not ready (%s)" % lease["state"]
    if not lease.get("checkpointable"):
        return "not checkpointable"
    if not (lease.get("pause_cmd") or lease.get("has_pause_cmd")):
        return "no pause_cmd"
    if lease.get("pinned"):
        return "pinned by the owner"
    if lease.get("priority") == "owner":
        return "owner priority"
    who = (lease.get("who") or "").lower()
    if any(p and p in who for p in cfg.get("protected") or []):
        return "protected (%s)" % lease.get("who")
    if not cfg.get("box_ssh"):
        return "no BROKER_BOX_SSH, cannot pause"
    if not any(rank(q.get("priority")) > rank(lease.get("priority")) and
               any(b["id"] == lease["id"] for b in blockers(q, holders)) for q in queued):
        return "no queued lease of strictly higher priority is waiting for it"
    return None


def check(decision, state, cfg):
    """(ok_decision, rejected): drop unknown ids and every pause/grant the fixed rules forbid.
    `state["leases"]` are lease dicts; `rejected` is a list of (what, why)."""
    d = decision if isinstance(decision, dict) else {}
    by_id = {x["id"]: x for x in state.get("leases", [])}
    holders = [x for x in by_id.values() if x["state"] in LIVE]
    queued = [x for x in by_id.values() if x["state"] == "queued"]
    ask = d.get("ask_owner")
    ok = {"grant": [], "pause": [], "ask_owner": ask if isinstance(ask, str) and ask.strip() else None,
          "reasons": str(d.get("reasons") or "")}
    rejected = []
    for kind in ("grant", "pause"):
        for lid in _ids(d.get(kind)):
            lease = by_id.get(lid)
            if lease is None:
                rejected.append(("%s %s" % (kind, lid), "unknown lease id"))
            elif lid in ok[kind]:
                continue
            elif kind == "grant" and lease["state"] != "queued":
                rejected.append(("grant " + lid, "not queued (%s)" % lease["state"]))
            elif kind == "pause" and pause_problem(lease, queued, holders, cfg):
                rejected.append(("pause " + lid, pause_problem(lease, queued, holders, cfg)))
            else:
                ok[kind].append(lid)
    return ok, rejected
