#!/usr/bin/env bash
# Deploy compute-broker (docs/COMPUTE-BROKER.md) to the hub host, next to ups-hub.
#
# Rsyncs src/compute-broker to ~/projects/compute-broker/, installs the user unit
# and restarts it. Stdlib only, so there is no venv to build. First time only:
#   loginctl enable-linger $USER; tailscale serve --bg --https=8812 http://127.0.0.1:8812
#
# Usage: HUB_HOST=<ssh host> ./scripts/deploy-broker.sh   (default host alias: pvt)
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
HOST="${HUB_HOST:-pvt}"
cd "$HERE/src"
ssh "$HOST" 'mkdir -p ~/projects/compute-broker ~/.config/systemd/user'
rsync -az --delete --exclude __pycache__ compute-broker "$HOST:projects/compute-broker/"
# The unit is installed once and never overwritten: the repo copy carries
# placeholder addresses, the real ones live in a drop-in on the host
# (~/.config/systemd/user/compute-broker.service.d/local.conf).
ssh "$HOST" 'U=~/.config/systemd/user/compute-broker.service; \
  [ -f "$U" ] || cp ~/projects/compute-broker/compute-broker/compute-broker.service "$U"; \
  systemctl --user daemon-reload && systemctl --user enable compute-broker >/dev/null 2>&1 \
  && systemctl --user restart compute-broker && sleep 2 && systemctl --user is-active compute-broker'
