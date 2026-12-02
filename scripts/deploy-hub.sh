#!/usr/bin/env bash
# Deploy ups-hub (the view-only server copy, docs/SPLIT-DESIGN.md) to the hub host.
#
# Like deploy.sh, it stamps sw.js with a hash of what the browser loads, so
# installed clients notice a new build. Here the hash also covers
# src/ups-hub/web-override (the hub's own app name and icons): a changed icon
# with an unchanged stamp would sit in the old cache-first icon cache forever.
#
# Usage: HUB_HOST=<ssh host> ./scripts/deploy-hub.sh   (default host alias: pvt)
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
HOST="${HUB_HOST:-pvt}"
cd "$HERE/src"
STAMP=$( { (cd ups-dash && find web -type f ! -name sw.js | LC_ALL=C sort | xargs cat);
           (cd ups-hub && find web-override -type f | LC_ALL=C sort | xargs cat); } \
         | sha256sum | cut -c1-12)
echo "build stamp: $STAMP"
ssh "$HOST" 'mkdir -p ~/projects/ups-hub'
rsync -az --delete --exclude __pycache__ --exclude '*.bak-*' ups-dash ups-hub "$HOST:projects/ups-hub/"
ssh "$HOST" "sed -i 's/__BUILD_STAMP__/$STAMP/' ~/projects/ups-hub/ups-dash/web/sw.js \
  && grep -q '$STAMP' ~/projects/ups-hub/ups-dash/web/sw.js && echo '  sw.js stamped' \
  && systemctl --user restart ups-hub && sleep 2 && systemctl --user is-active ups-hub"
