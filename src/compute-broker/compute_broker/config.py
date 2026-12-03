"""Settings from the environment (the systemd unit's Environment= lines). No secrets here."""

import os


def load(env=None):
    """Read every BROKER_* variable into one dict, with the documented defaults."""
    e = os.environ if env is None else env

    def get(name, default):
        return e.get(name) or default

    return {
        "port": int(get("BROKER_PORT", "8812")),
        "bind": get("BROKER_BIND", "127.0.0.1"),
        "db": os.path.expanduser(get("BROKER_DB", "~/.local/share/compute-broker/broker.db")),
        "jetson_url": get("BROKER_JETSON_URL", "http://10.0.0.10:8088"),
        "hub_url": get("BROKER_HUB_URL", "http://127.0.0.1:8088"),
        "idle_min": float(get("BROKER_IDLE_MIN", "30")),
        "idle_mode": get("BROKER_IDLE_MODE", "dry"),
        "load_max": float(get("BROKER_LOAD_MAX", "0.7")),
        "gpu_busy_max": float(get("BROKER_GPU_BUSY_MAX", "5")),
        "ignore_procs": set(p.strip() for p in get("BROKER_IGNORE_GPU_PROCS", "").split(",") if p.strip()),
        "notify": get("BROKER_NOTIFY", ""),
        "scheduler_cmd": get("BROKER_SCHEDULER_CMD", ""),
        "protected": [p.strip().lower() for p in get("BROKER_PROTECTED", "trading,algo").split(",") if p.strip()],
        "box_ssh": get("BROKER_BOX_SSH", ""),
        "tz": get("BROKER_TZ", "Asia/Kolkata"),
    }
