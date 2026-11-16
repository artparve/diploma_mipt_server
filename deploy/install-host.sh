#!/bin/sh
set -eu
cd "$(dirname "$0")"

apt-get update
DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l apt-get install -y --no-install-recommends \
    postgresql python3-fastapi python3-uvicorn python3-psycopg python3-alembic python3-sqlalchemy python3-jsonschema \
    docker.io docker-compose-v2 python3-prometheus-client

systemctl start postgresql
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
fi

install -d /etc/systemd/system/mipt-site.service.d
install -m 0644 mipt-site.conf /etc/systemd/system/mipt-site.service.d/ccrqs.conf
if [ ! -e /usr/local/sbin/mipt-deploy.legacy ]; then
    cp -p /usr/local/sbin/mipt-deploy /usr/local/sbin/mipt-deploy.legacy
fi
install -m 0755 mipt-deploy.py /usr/local/sbin/mipt-deploy
systemctl daemon-reload

assets="$(cd ../monitoring && pwd)"
(cd monitoring && sh install.sh "$assets")
