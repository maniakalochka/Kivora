#!/usr/bin/env bash
# Run only on an existing Kivora cluster as root via "docker compose exec -T db".
set -euo pipefail
sql=(psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB")
if [[ $("${sql[@]}" -Atc "SELECT 1 FROM pg_roles WHERE rolname='kivora_outbox'") == 1 ]]; then
    echo 'The outbox role already exists. Its password was left unchanged.'
    exit 0
fi
BAO_TOKEN=$(bao write -field=token auth/approle/login \
    role_id=@/run/identity/role-id secret_id=@/run/identity/secret-id)
export BAO_TOKEN
trap 'bao token revoke -self >/dev/null' EXIT
password=$(bao kv get -mount=kivora -field=value postgres/outbox)
[[ -n "$password" ]]
printf '%s\n%s\n' "$password" "$password" | "${sql[@]}" -1 \
    -c 'CREATE ROLE kivora_outbox LOGIN' -c '\password kivora_outbox'
unset password
