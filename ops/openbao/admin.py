"""Operator commands for an already initialized and unsealed OpenBao."""

import argparse
import os
import secrets
import ssl
import sys
from contextlib import contextmanager
from getpass import getpass
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

POLICIES = Path(__file__).with_name("policies")
ROLES = {
    "api": ["api", "encrypt", "github-decrypt"],
    "worker": ["worker"],
    "migrate": ["migrate"],
    "db": ["db"],
    "rewrap": ["rewrap"],
    "redis": ["redis"],
    "rabbitmq": ["rabbitmq"],
    "outbox": ["outbox"],
    "connector": ["decrypt"],
}
POSTGRES = ("postgres", "api", "worker", "migrate", "rewrap", "outbox")
SERVICE_PASSWORDS = (
    "redis/api",
    "redis/worker",
    "rabbitmq/publisher",
    "rabbitmq/worker",
    "rabbitmq/admin",
)
KEYS = ("kivora-github", "kivora-credentials")


class Admin:
    def __init__(self, client: httpx.Client):
        self.client = client

    def request(self, path, body=None, *, missing_ok=False):
        response = self.client.request("GET" if body is None else "POST", path, json=body)
        if missing_ok and response.status_code == 404:
            return None
        if not response.is_success:
            raise SystemExit(f"OpenBao refused {path} (HTTP {response.status_code})")
        return response.json().get("data") if response.content else None

    def setup(self, root):
        roles = ("db", "migrate", "api", "worker", "outbox", "rabbitmq", "redis")
        if any((root / role / "secret-id").exists() for role in roles):
            raise SystemExit("Identity already exists. Use issue to rotate individual roles.")
        self.configure()
        self.seed_postgres()
        self.seed_services()
        for role in roles:
            print(f"{role} SecretID accessor:", self.issue(role, root))

    def configure(self):
        mounts = self.request("sys/mounts")
        if "kivora/" not in mounts:
            self.request("sys/mounts/kivora", {"type": "kv", "options": {"version": "2"}})
        elif (
            mounts["kivora/"]["options"].get("version") != "2" or mounts["kivora/"]["type"] != "kv"
        ):
            raise SystemExit("Expected KV v2 at kivora/")
        if "transit/" not in mounts:
            self.request("sys/mounts/transit", {"type": "transit"})
        if "approle/" not in self.request("sys/auth"):
            self.request("sys/auth/approle", {"type": "approle"})
        for key in KEYS:
            path = f"transit/keys/{key}"
            if self.request(path, missing_ok=True) is None:
                self.request(path, {"type": "aes256-gcm96", "derived": True})
            info = self.request(path)
            if (
                not info["derived"]
                or info["exportable"]
                or info["allow_plaintext_backup"]
                or info["type"] != "aes256-gcm96"
            ):
                raise SystemExit("Incompatible Transit key")
        for policy in sorted(POLICIES.glob("*.hcl")):
            self.request(f"sys/policies/acl/kivora-{policy.stem}", {"policy": policy.read_text()})
        for role, policies in ROLES.items():
            self.request(
                f"auth/approle/role/kivora-{role}",
                {
                    "bind_secret_id": True,
                    "secret_id_ttl": "1h" if role == "db" else "720h",
                    "token_ttl": "10m",
                    "token_max_ttl": "1h",
                    "token_explicit_max_ttl": "1h",
                    "token_no_default_policy": True,
                    "token_policies": [f"kivora-{name}" for name in ["session", *policies]],
                },
            )

    def rotate(self, key):
        self.request(f"transit/keys/{key}/rotate", {})
        return self.request(f"transit/keys/{key}")["latest_version"]

    def seed_postgres(self):
        self.seed(f"postgres/{role}" for role in POSTGRES)

    def seed_services(self):
        self.seed((*SERVICE_PASSWORDS, "redis/rate-key"))

    def rotate_service(self, name):
        if name not in SERVICE_PASSWORDS:
            raise ValueError("Unknown service password")
        path = f"kivora/data/{name}"
        version = self.request(path)["metadata"]["version"]
        return self.request(
            path, {"data": {"value": secrets.token_urlsafe(36)}, "options": {"cas": version}}
        )["version"]

    def seed(self, names):
        for name in names:
            path = f"kivora/data/{name}"
            if self.request(path, missing_ok=True) is None:
                self.request(
                    path, {"data": {"value": secrets.token_urlsafe(36)}, "options": {"cas": 0}}
                )

    def issue(self, role, root):
        path = f"auth/approle/role/kivora-{role}"
        directory = root / role
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if directory.is_symlink() or directory.stat().st_mode & 0o077:
            raise SystemExit("Identity directory must be private (0700)")
        role_id = self.request(f"{path}/role-id")["role_id"]
        data = self.request(f"{path}/secret-id", {})
        for name, value in (("role-id", role_id), ("secret-id", data["secret_id"])):
            with NamedTemporaryFile(dir=directory, mode="w", delete=False) as temp:
                temp.write(value)
                os.fchmod(temp.fileno(), 0o400)
            os.replace(temp.name, directory / name)
        return data["secret_id_accessor"]

    def revoke_sessions(self, role):
        # This needs privileged accessor lookup. Restrict it to the incident operator.
        count = 0
        for accessor in self.request("auth/token/accessors?list=true")["keys"]:
            body = {"accessor": accessor}
            info = self.request("auth/token/lookup-accessor", body, missing_ok=True)
            if (
                info
                and info.get("path") == "auth/approle/login"
                and (info.get("meta") or {}).get("role_name") == f"kivora-{role}"
            ):
                self.request("auth/token/revoke-accessor", body)
                count += 1
        return count

    def revoke(self, role, accessor):
        self.request(
            f"auth/approle/role/kivora-{role}/secret-id-accessor/destroy",
            {"secret_id_accessor": accessor},
        )


@contextmanager
def operator(client, username):
    if username is None:
        client.headers["Authorization"] = "Bearer " + getpass("Operator token: ")
        yield Admin(client)
        return

    if not username.replace("-", "").isalnum():
        raise SystemExit("Invalid username")
    response = client.post(
        f"auth/userpass/login/{username}", json={"password": getpass("Password: ")}
    )
    if not response.is_success:
        raise SystemExit("Login failed")
    client.headers["Authorization"] = "Bearer " + response.json()["auth"]["client_token"]
    try:
        yield Admin(client)
    finally:
        client.post("auth/token/revoke-self", json={}).raise_for_status()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8200)
    parser.add_argument("--ca", type=Path, help="use HTTPS and this CA certificate")
    parser.add_argument("--user", help="authenticate with an existing OpenBao userpass account")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("setup", help="provision a new Kivora instance after manual unseal")
    setup.add_argument("--directory", type=Path, default=Path("secrets/openbao"))
    commands.add_parser("configure")
    commands.add_parser("seed-postgres")
    commands.add_parser("seed-services")
    issue = commands.add_parser("issue")
    issue.add_argument("role", choices=ROLES)
    issue.add_argument("--directory", type=Path, default=Path("secrets/openbao"))
    revoke = commands.add_parser("revoke")
    revoke.add_argument("role", choices=ROLES)
    revoke.add_argument("accessor")
    sessions = commands.add_parser("revoke-sessions")
    sessions.add_argument("role", choices=ROLES)
    change = commands.add_parser("rotate-service")
    change.add_argument("name", choices=SERVICE_PASSWORDS)
    rotate = commands.add_parser("rotate")
    rotate.add_argument("key", choices=KEYS)
    put = commands.add_parser("put")
    put.add_argument("path")
    put.add_argument("--file", type=Path)
    args = parser.parse_args()
    if not sys.stdin.isatty():
        raise SystemExit("Use an interactive terminal")
    os.umask(0o077)
    scheme = "https" if args.ca else "http"
    with (
        httpx.Client(
            timeout=15,
            base_url=f"{scheme}://127.0.0.1:{args.port}/v1/",
            verify=ssl.create_default_context(cafile=args.ca) if args.ca else True,
            trust_env=False,
        ) as client,
        operator(client, args.user) as admin,
    ):
        match args.command:
            case "setup":
                admin.setup(args.directory)
            case "configure":
                admin.configure()
            case "seed-services":
                admin.seed_services()
            case "seed-postgres":
                admin.seed_postgres()
            case "issue":
                print("SecretID accessor:", admin.issue(args.role, args.directory))
            case "revoke":
                admin.revoke(args.role, args.accessor)
            case "revoke-sessions":
                print("Sessions revoked:", admin.revoke_sessions(args.role))
            case "rotate-service":
                print("KV version:", admin.rotate_service(args.name))
                print(
                    "Rebuild bootstrap files and restart the server and clients before resuming traffic."
                )
            case "rotate":
                print("Current key version:", admin.rotate(args.key))
            case "put":
                if not all(part.replace("-", "").isalnum() for part in args.path.split("/")):
                    raise SystemExit("Invalid KV path")
                value = args.file.read_text() if args.file else getpass("Value: ")
                if not value.strip():
                    raise SystemExit("Empty value")
                admin.request(f"kivora/data/{args.path}", {"data": {"value": value}})


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPError, OSError, ValueError, KeyError:
        sys.exit("OpenBao operation failed")
