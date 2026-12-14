#!/bin/sh
set -eu
container=$(cat /etc/ccrqs/shared-caddy)
candidate=$(mktemp)
trap 'rm -f "$candidate"' 0

docker exec "$container" cat /etc/caddy/Caddyfile > "$candidate"
printf '\n' >> "$candidate"
cat /etc/ccrqs/shared.Caddyfile >> "$candidate"
docker exec -i "$container" sh -c 'cat > /config/ccrqs.Caddyfile' < "$candidate"

# Compare the active config before reloading so the timer can also repair a
# Caddy recreation or a reload using only the other site's mounted Caddyfile.
if docker exec "$container" wget -qO- http://127.0.0.1:2019/config/ > "$candidate"; then
    if docker exec "$container" caddy adapt --config /config/ccrqs.Caddyfile --adapter caddyfile |
        python3 -c 'import json, sys; sys.exit(json.load(sys.stdin) != json.load(open(sys.argv[1])))' "$candidate"; then
        exit 0
    fi
fi
docker exec "$container" caddy validate --config /config/ccrqs.Caddyfile --adapter caddyfile
docker exec "$container" caddy reload --config /config/ccrqs.Caddyfile --adapter caddyfile
