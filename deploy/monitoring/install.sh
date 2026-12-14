#!/bin/sh
set -eu

assets=$1
config=/opt/ccrqs-monitoring
install -d -o root -g root -m 0755 "$config"
install -d -o root -g root -m 0700 "$config/secrets"
install -d -o deploy -g deploy -m 0755 "$config/dashboards"

install -m 0644 compose.yaml prometheus.yaml "$config/"
sed 's|http://prometheus:9090|http://127.0.0.1:9090|' \
    "$assets/grafana/provisioning/datasources/prometheus.yaml" > "$config/grafana-datasource.yaml"
install -m 0644 "$assets/grafana/provisioning/dashboards/ccrqs.yaml" "$config/grafana-dashboard-provider.yaml"
for dashboard in "$assets/grafana/dashboards/"*.json; do
    destination="$config/dashboards/${dashboard##*/}"
    if [ ! -e "$destination" ]; then
        install -o deploy -g deploy -m 0644 "$dashboard" "$destination"
    fi
done
if [ ! -s "$config/secrets/grafana-admin-password" ]; then
    staging=$(mktemp "$config/secrets/.grafana-password.XXXXXX")
    trap 'rm -f "$staging"' 0
    openssl rand -hex 24 > "$staging"
    install -o root -g 472 -m 0440 "$staging" "$config/secrets/grafana-admin-password"
    rm -f "$staging"
    trap - 0
fi

install -m 0644 ccrqs-monitoring.service /etc/systemd/system/ccrqs-monitoring.service
visudo -cf ccrqs-monitoring.sudoers
install -m 0440 ccrqs-monitoring.sudoers /etc/sudoers.d/ccrqs-monitoring
install -d -m 0755 /etc/systemd/system/mipt-site.service.d
install -m 0644 mipt-site.conf /etc/systemd/system/mipt-site.service.d/monitoring.conf
systemctl daemon-reload
systemctl enable --now docker
if [ -d /opt/mipt-site/current ]; then
    systemctl restart mipt-site
fi
systemctl enable --now ccrqs-monitoring.service
