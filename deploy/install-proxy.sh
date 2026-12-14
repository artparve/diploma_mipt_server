#!/bin/sh
set -eu

install -d -m 0755 /etc/ccrqs
if [ -s /etc/ccrqs/shared-caddy ]; then
    upstream=$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}')
    printf '%s\n' "$upstream" | grep -Eq '^[0-9]+(\.[0-9]+){3}$'
    install -m 0755 caddy-sync.sh /usr/local/sbin/ccrqs-caddy-sync
    sed "s/127.0.0.1:8000/$upstream:8001/" ccrqs.Caddyfile > /etc/ccrqs/shared.Caddyfile
    sed "s/DOCKER_GATEWAY/$upstream/" ccrqs-proxy.socket > /etc/systemd/system/ccrqs-proxy.socket
    install -m 0644 ccrqs-proxy.service ccrqs-caddy-sync.service ccrqs-caddy-sync.timer /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now ccrqs-proxy.socket
    systemctl start ccrqs-caddy-sync.service
    systemctl enable --now ccrqs-caddy-sync.timer
    exit 0
fi

if ! command -v caddy >/dev/null; then
    if [ -n "$(ss -H -ltn 'sport = :80 or sport = :443')" ]; then
        printf '%s\n' 'Ports 80/443 already in use. Configure the existing Caddy integration first.' >&2
        exit 1
    fi
    install -d -m 0755 /etc/apt/keyrings
    curl -fsSL https://dl.cloudsmith.io/public/caddy/stable/gpg.key -o /etc/apt/keyrings/ccrqs-caddy.asc
    chmod 0644 /etc/apt/keyrings/ccrqs-caddy.asc
    cat > /etc/apt/sources.list.d/caddy-stable.list <<'CADDY'
deb [signed-by=/etc/apt/keyrings/ccrqs-caddy.asc] https://dl.cloudsmith.io/public/caddy/stable/deb/debian any-version main
CADDY
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends caddy
fi

install -m 0644 ccrqs.Caddyfile /etc/ccrqs/site.Caddyfile
if ! grep -Fxq 'import /etc/ccrqs/site.Caddyfile' /etc/caddy/Caddyfile; then
    candidate=$(mktemp /etc/caddy/.ccrqs.XXXXXX)
    trap 'rm -f "$candidate"' 0
    cat /etc/caddy/Caddyfile > "$candidate"
    printf '\nimport /etc/ccrqs/site.Caddyfile\n' >> "$candidate"
    caddy validate --config "$candidate" --adapter caddyfile
    install -m 0644 "$candidate" /etc/caddy/Caddyfile
fi
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
systemctl enable --now caddy
systemctl reload caddy
