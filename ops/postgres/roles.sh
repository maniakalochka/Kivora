# Sourced once by the official entrypoint. psql hashes passwords on the client.
for role in migrate api worker outbox rewrap; do
    docker_process_sql -c "CREATE ROLE kivora_$role LOGIN"
    password=$(<"/run/bootstrap/$role")
    printf '%s\n%s\n' "$password" "$password" | docker_process_sql -c "\\password kivora_$role"
    unset password
done
docker_process_sql -c 'GRANT CREATE ON SCHEMA public TO kivora_migrate'
unset POSTGRES_PASSWORD
rm -f /run/bootstrap/{postgres,migrate,api,worker,outbox,rewrap}
