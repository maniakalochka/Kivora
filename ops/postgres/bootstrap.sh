#!/usr/bin/env bash
set -euo pipefail
# The unprivileged postgres process never needs the AppRole files.
if [[ ! -s "$PGDATA/PG_VERSION" ]]; then
    BAO_TOKEN=$(bao write -field=token auth/approle/login \
        role_id=@/run/identity/role-id secret_id=@/run/identity/secret-id)
    export BAO_TOKEN
    trap 'bao token revoke -self >/dev/null' EXIT
    for role in postgres migrate api worker outbox rewrap; do
        file="/run/bootstrap/$role"
        (umask 077; bao kv get -mount=kivora -field=value "postgres/$role" > "$file")
        [[ -s "$file" ]]
        chown postgres:postgres "$file"
    done
    bao token revoke -self >/dev/null
    trap - EXIT
    unset BAO_TOKEN
    export POSTGRES_PASSWORD_FILE=/run/bootstrap/postgres
fi
exec docker-entrypoint.sh "$@"
