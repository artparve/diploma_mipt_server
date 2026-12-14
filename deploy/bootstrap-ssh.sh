#!/bin/sh
set -eu

public_key=$1
shared_caddy=${2:-}
ssh-keygen -lf "$public_key"
getent passwd deploy >/dev/null || useradd --system --user-group --home-dir /home/deploy --shell /bin/sh deploy
deploy_home=$(getent passwd deploy | cut -d: -f6)
if [ ! -d "$deploy_home" ]; then
    install -d -o root -g root -m 0755 "$deploy_home"
fi
if [ ! -d "$deploy_home/.ssh" ]; then
    install -d -o root -g root -m 0755 "$deploy_home/.ssh"
fi

install -d -m 0755 /usr/local/lib/ccrqs/deploy /usr/local/lib/ccrqs/monitoring /etc/ccrqs
cp -R "$(dirname "$0")/." /usr/local/lib/ccrqs/deploy/
cp -R "$(dirname "$0")/../monitoring/." /usr/local/lib/ccrqs/monitoring/
install -m 0755 "$(dirname "$0")/ssh-command.sh" /usr/local/sbin/ccrqs-ssh-command
printf '%s\n' 'deploy ALL=(root) NOPASSWD: /usr/local/lib/ccrqs/deploy/install-host.sh ""' > /run/ccrqs-provision.sudoers
visudo -cf /run/ccrqs-provision.sudoers
install -m 0440 /run/ccrqs-provision.sudoers /etc/sudoers.d/ccrqs-provision

if [ -n "$shared_caddy" ]; then
    docker inspect --type container "$shared_caddy" >/dev/null
    printf '%s\n' "$shared_caddy" > /etc/ccrqs/shared-caddy
fi

key_line=$(printf 'restrict,command="/usr/local/sbin/ccrqs-ssh-command" %s' "$(cat "$public_key")")
authorized_keys="$deploy_home/.ssh/authorized_keys"
if [ ! -e "$authorized_keys" ]; then
    install -o root -g root -m 0644 /dev/null "$authorized_keys"
fi
if ! grep -Fxq "$key_line" "$authorized_keys"; then
    printf '\n%s\n' "$key_line" >> "$authorized_keys"
fi
