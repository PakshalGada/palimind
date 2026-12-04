# Self-hosting PaliMind

PaliMind is local-first. The API binds to loopback and generates its own
bearer token; nothing is exposed unless you opt in. The packaged deployments
keep that default and add health checks.

## Docker

The root `Dockerfile` builds the backend and the web UI; `compose.yaml` runs
PaliMind with Ollama on the host loopback.

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
# put that value in .env as PALIMIND_API_TOKEN

docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

Open `http://127.0.0.1:8000/ui?token=<the-token>` once. The token becomes an
HttpOnly cookie for the same origin.

- The host port is bound to `127.0.0.1`; only this machine can reach it.
- Inside the container `PALIMIND_ALLOW_REMOTE=true` is required because the
  browser arrives from the Docker bridge. The token is still mandatory, and
  the container drops all capabilities and sets `no-new-privileges`.
- Data lives in the `palimind-data` volume at `/data` (including the SQLite
  state database, memories and the generated API token file).
- Ollama is published to `127.0.0.1:11434` and reached as
  `http://ollama:11434`.
- Optional Python extras: `PALIMIND_EXTRAS="[browser]" docker compose build`.
- GPU: use the [Ollama GPU instructions](https://docs.ollama.com/docker) or a
  `docker-compose.override.yaml`; the default compose file is CPU-neutral.

Health: `docker compose ps` shows `healthy`; the same probe is available as
`docker compose exec palimind python -m palimind.healthcheck`.

## systemd

The unit in `deploy/systemd/palimind.service` runs the backend as an
unprivileged `palimind` user on `127.0.0.1:8000` with strict filesystem
protection.

```bash
sudo useradd --system --home /var/lib/palimind --shell /usr/sbin/nologin palimind
sudo mkdir -p /opt/palimind
sudo rsync -a --exclude .git --exclude node_modules ./ /opt/palimind/
sudo python3 -m venv /opt/palimind/.venv
sudo /opt/palimind/.venv/bin/pip install /opt/palimind/packages/backend
sudo install -Dm644 /opt/palimind/deploy/systemd/palimind.service \
  /etc/systemd/system/palimind.service
sudo install -Dm600 /opt/palimind/deploy/systemd/palimind.env.example \
  /etc/palimind/palimind.env
sudo systemctl daemon-reload
sudo systemctl enable --now palimind
curl -fsS http://127.0.0.1:8000/health
```

The service writes only `/var/lib/palimind` (`StateDirectory`), uses
`ProtectSystem=strict`, `ProtectHome=read-only`, `NoNewPrivileges=yes` and
`UMask=0077`. `ExecStartPost` waits up to 60 seconds for `/health` and marks
the unit failed if it never becomes ready.

Local-only installs need no token in `/etc/palimind/palimind.env`: the server
generates one under `/var/lib/palimind` and the loopback UI receives it as an
HttpOnly cookie. Uncomment `PALIMIND_ALLOW_REMOTE=true` and set a 24+ character
`PALIMIND_API_TOKEN` only when placing a TLS reverse proxy in front of it.

## Exposing deliberately

Remote access is refused unless `PALIMIND_ALLOW_REMOTE=true` and
`PALIMIND_API_TOKEN` is at least 24 characters; the server validates this at
startup and exits otherwise. Terminate TLS at a reverse proxy, keep the
container bind on loopback or the private network, and never set
`PALIMIND_AUTH_DISABLED` on an exposed host.

Back up the data directory or the `palimind-data` volume; it contains the
state database, credentials/vault keys and agent workspaces.

Provider runtimes (Codex, Claude, OpenCode, Gemini, …) are detected from
`PATH` or their `PALIMIND_*_COMMAND` variables and exposed under
`/api/v2/providers/runtimes`. Updates are dry-run by default; set
`PALIMIND_ALLOW_RUNTIME_UPDATES=1` to allow the fixed installer commands, or
set `PALIMIND_<ID>_UPDATE_COMMAND` for a custom one. The API never accepts a
command from the request body.
