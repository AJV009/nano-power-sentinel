#!/usr/bin/env bash
# Install the `w7900` command and point it at the broker, here or on another machine.
#
# Usage: scripts/install-w7900-cli.sh <broker-url> [ssh-host]
#   e.g. scripts/install-w7900-cli.sh https://hub.example.ts.net:8812 gpu-client
# Packs src/compute-broker/client/w7900_cli into ONE executable file (python3 -m zipapp), then writes
# ~/.local/bin/w7900 and ~/.config/w7900/broker (the URL). $W7900_BROKER overrides it at run time.
# Set W7900_BUILD_ONLY=<file> to only build the single file there (used by the tests).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PKG="$ROOT/src/compute-broker/client/w7900_cli"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
mkdir "$STAGE/w7900_cli"
cp "$PKG"/*.py "$STAGE/w7900_cli/"
printf "import sys\nfrom w7900_cli.cli import main\nsys.exit(main())\n" > "$STAGE/__main__.py"   # zipapp -m drops the exit code
mkdir "$STAGE/out"
python3 -m zipapp "$STAGE" -o "$STAGE/out/w7900" -p "/usr/bin/env python3"
chmod 755 "$STAGE/out/w7900"
if [ -n "${W7900_BUILD_ONLY:-}" ]; then cp "$STAGE/out/w7900" "$W7900_BUILD_ONLY"; exit 0; fi
URL="${1:?usage: install-w7900-cli.sh <broker-url> [ssh-host]}"
HOST="${2:-}"
SRC="$STAGE/out/w7900"
if [ -z "$HOST" ]; then
  mkdir -p ~/.local/bin ~/.config/w7900
  install -m 755 "$SRC" ~/.local/bin/w7900
  printf '%s\n' "$URL" > ~/.config/w7900/broker
else
  ssh "$HOST" 'mkdir -p ~/.local/bin ~/.config/w7900'
  ssh "$HOST" 'cat > ~/.local/bin/w7900 && chmod 755 ~/.local/bin/w7900' < "$SRC"
  ssh "$HOST" "printf '%s\n' '$URL' > ~/.config/w7900/broker"
fi
echo "w7900 installed${HOST:+ on $HOST}; broker $URL"
