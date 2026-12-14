#!/bin/bash
set -eu
cd "$(dirname "$0")"

exec 9>/run/lock/ccrqs-provision.lock
flock 9

install_missing() {
    local package
    local -a missing=()
    for package in "$@"; do
        if ! dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null | grep -qx installed; then
            missing+=("$package")
        fi
    done
    if (( ${#missing[@]} )); then
        apt-get update
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"
    fi
}

packages=(
    ca-certificates curl openssl postgresql sudo
    python3-fastapi python3-uvicorn python3-psycopg python3-alembic
    python3-sqlalchemy python3-jsonschema python3-prometheus-client
)
install_missing "${packages[@]}"

if ! command -v docker >/dev/null; then
    . /etc/os-release
    test "$ID" = ubuntu
    install -d -m 0755 /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod 0644 /etc/apt/keyrings/docker.asc
    cat > /etc/apt/sources.list.d/docker.sources <<DOCKER
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
DOCKER
    install_missing docker-ce docker-ce-cli containerd.io docker-compose-plugin
elif ! docker compose version >/dev/null 2>&1; then
    if [ -e /etc/apt/sources.list.d/docker.sources ] || [ -e /etc/apt/sources.list.d/docker.list ]; then
        install_missing docker-compose-plugin
    else
        install_missing docker-compose-v2
    fi
fi
systemctl enable --now docker postgresql
docker compose version

if ! runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_roles WHERE rolname = 'deploy'" | grep -qx 1; then
    runuser -u postgres -- createuser deploy
fi
if ! runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_database WHERE datname = 'ccrqs'" | grep -qx 1; then
    runuser -u postgres -- createdb --owner=deploy ccrqs
fi
runuser -u deploy -- psql -d ccrqs -v ON_ERROR_STOP=1 -tAc 'SELECT current_user' | grep -qx deploy

if [ ! -e /etc/mipt-site.env ]; then
    umask 077
    env_staging=$(mktemp /etc/mipt-site.env.XXXXXX)
    trap 'rm -f "$env_staging"' 0
    {
        printf 'CCRQS_DATABASE_URL=postgresql:///ccrqs\n'
        printf 'CCRQS_PUBLIC_ORIGIN=https://mipt.artparve.ru\n'
        printf 'CCRQS_PRODUCER_ID=experiments\n'
        printf 'CCRQS_IMPORT_TOKEN=%s\n' "$(openssl rand -hex 32)"
        printf 'CCRQS_ADMIN_LOGIN=ccrqs-admin\n'
        printf 'CCRQS_ADMIN_PASSWORD=%s\n' "$(openssl rand -hex 20)"
    } > "$env_staging"
    mv "$env_staging" /etc/mipt-site.env
    trap - 0
    umask 022
fi

if ! grep -q '^CCRQS_PRODUCER_ID=' /etc/mipt-site.env; then
    printf '\nCCRQS_PRODUCER_ID=experiments\n' >> /etc/mipt-site.env
fi

install -d -o deploy -g deploy -m 0755 /opt/mipt-site
install -d -m 0755 /etc/systemd/system/mipt-site.service.d
if [ "$(systemctl show mipt-site.service -p LoadState --value)" = not-found ]; then
    install -m 0644 mipt-site.service /etc/systemd/system/mipt-site.service
fi
install -m 0644 mipt-site.conf /etc/systemd/system/mipt-site.service.d/ccrqs.conf
install -m 0755 mipt-deploy.py /usr/local/sbin/mipt-deploy

printf '%s\n' 'deploy ALL=(root) NOPASSWD: /usr/bin/systemctl restart mipt-site.service' > /run/ccrqs-site.sudoers
visudo -cf /run/ccrqs-site.sudoers
install -m 0440 /run/ccrqs-site.sudoers /etc/sudoers.d/ccrqs-site

sh install-proxy.sh
systemctl daemon-reload
systemctl enable mipt-site
assets="$(cd ../monitoring && pwd)"
(cd monitoring && sh install.sh "$assets")
