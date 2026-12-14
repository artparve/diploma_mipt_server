#!/bin/sh
set -eu

case "${SSH_ORIGINAL_COMMAND:-}" in
    provision) exec /usr/bin/sudo -n /usr/local/lib/ccrqs/deploy/install-host.sh ;;
    '') exec /usr/local/sbin/mipt-deploy ;;
    *) printf '%s\n' 'Unsupported CCRQS SSH command' >&2; exit 64 ;;
esac
