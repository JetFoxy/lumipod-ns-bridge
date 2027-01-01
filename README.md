# lumipod-ns-bridge

English | [Русский](README.ru.md)

A private, standalone service that pulls glucose readings, pump delivery history, and app events from the Lumipod vendor cloud and forwards them, deduplicated, to a Nightscout site as entries, treatments, and devicestatus. It only reads from the vendor cloud (no writes) and exchanges credentials directly between the vendor API and your Nightscout instance; it is not a fork or component of any app, and no data passes through a third party. The design spec and locked identifiers are kept in the private development repository, outside this service tree.

## Quickstart

Requires Python 3.11 or newer.

```sh
cd /path/to/lumipod-ns-bridge
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e ".[dev]"
cp config.example.toml config.toml
$EDITOR config.toml
```

Fill in the four credential fields with placeholders replaced by real values (account, password, Nightscout URL, API secret). Check the configuration and conversion without touching Nightscout:

```sh
.venv/bin/python -m lumipod2ns.main --config config.toml --dry-run
```

Each pending entry, treatment, and devicestatus document is printed as one JSON line; nothing is posted and `state.json` is not updated. When the output looks right, do one real poll:

```sh
.venv/bin/python -m lumipod2ns.main --config config.toml --once
```

And then run it as a long-lived daemon (polls every `poll_interval_sec`, backs off up to 600 s on errors):

```sh
.venv/bin/python -m lumipod2ns.main --config config.toml
```

Tests (dev dependency `pytest`):

```sh
.venv/bin/python -m pytest -q
```

## Configuration

Config is read from the `[lumipod2ns]` TOML table: `./config.toml` is used automatically when it exists, `--config PATH` forces an explicit file (missing file is an error), and with no `config.toml` present the service runs from environment variables alone. Every field can also be set through an environment variable with the `LUMIPOD2NS_` prefix and upper-case name, which takes precedence over the TOML value (for example `LUMIPOD2NS_LUMIPOD_PASSWORD`). `lumipod_password` is required.

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `lumipod_username` | string | `""` | Vendor cloud account login. |
| `lumipod_password` | string | `""` | Vendor cloud password (required; prefer the env override in production). |
| `ns_url` | string | `""` | Nightscout base URL, e.g. `https://ns.example` without trailing `/api/v1`. |
| `ns_secret` | string | `""` | Nightscout API secret (`api-secret`), sent hashed for API v1; also used as the bearer token for API v3. |
| `poll_interval_sec` | integer | `300` | Seconds between polls in daemon mode. |
| `backfill_days` | integer | `14` | How far back from first-run time to convert and upload history. |
| `upload_glucose` | boolean | `true` | Forward CGM `sgv` entries in addition to treatments and devicestatus. |
| `state_path` | string | `state.json` | Path to the persisted seen-state file; keep it on durable storage. |

Environment example:

```sh
LUMIPOD2NS_LUMIPOD_USERNAME='<account>' \
LUMIPOD2NS_LUMIPOD_PASSWORD='<password>' \
LUMIPOD2NS_NS_URL='https://<your-nightscout>' \
LUMIPOD2NS_NS_SECRET='<api-secret>' \
.venv/bin/python -m lumipod2ns.main
```

## systemd

Install the service tree at `/opt/lumipod-ns-bridge`, create the venv there as in the quickstart, write `/opt/lumipod-ns-bridge/config.toml` with an absolute writable state path:

```toml
[lumipod2ns]
state_path = "/var/lib/lumipod-ns-bridge/state.json"
```

The unit's `StateDirectory=lumipod-ns-bridge` creates and owns `/var/lib/lumipod-ns-bridge` for `User=lumipod`. If you prefer to keep state inside the install tree instead, use the default `state_path = "state.json"` and run `sudo chown -R lumipod:lumipod /opt/lumipod-ns-bridge` once.

Then:

```sh
sudo cp lumipod-ns-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lumipod-ns-bridge
journalctl -u lumipod-ns-bridge -f
```

Adjust `User`, `Group`, `WorkingDirectory`, and paths in `lumipod-ns-bridge.service` to your host. The unit example sets `Environment=TZ=Europe/Moscow`; see the timezone note under Troubleshooting.

## Docker

### Docker Compose

```sh
mkdir -p lumipod-data && sudo chown 1000:1000 lumipod-data
cp lumipod.env.example lumipod.env
$EDITOR lumipod.env
docker compose up -d --build
docker compose logs -f
```

`lumipod.env` and `lumipod-data/` are git-ignored. The container runs as the non-root user `lumipod` (uid/gid 1000), so the host directory bind-mounted at `/data` must be writable by uid 1000 (the `chown` above). The state file defaults to `/data/state.json` inside the container via `ENV LUMIPOD2NS_STATE_PATH=/data/state.json`, so it persists on the mounted volume across restarts and recreations. `TZ` defaults to `Europe/Moscow` and can be overridden from the host environment (`TZ=... docker compose up -d`).

### Plain `docker run`

```sh
docker build -t lumipod-ns-bridge .
docker run -d --name lumipod-ns-bridge --restart unless-stopped \
  -e TZ=Europe/Moscow \
  -e LUMIPOD2NS_LUMIPOD_USERNAME='<account>' \
  -e LUMIPOD2NS_LUMIPOD_PASSWORD='<password>' \
  -e LUMIPOD2NS_NS_URL='https://<your-nightscout>' \
  -e LUMIPOD2NS_NS_SECRET='<api-secret>' \
  -v "$PWD/lumipod-data:/data" \
  lumipod-ns-bridge
```

No `LUMIPOD2NS_STATE_PATH` override is needed: the image sets it to `/data/state.json`, so mounting a volume at `/data` is enough to persist seen-state. Make the host directory writable by uid 1000 first (`sudo chown 1000:1000 lumipod-data`).

Or mount a config file read-only and pass `--config`:

```sh
docker run -d --name lumipod-ns-bridge --restart unless-stopped \
  -e TZ=Europe/Moscow \
  -v "$PWD/config.toml:/config/config.toml:ro" \
  -v "$PWD/lumipod-data:/data" \
  lumipod-ns-bridge python -m lumipod2ns.main --config /config/config.toml
```

The image is based on `python:3.12-slim`, installs the `tzdata` zone database plus `requests` and `pycryptodome`, copies `src/` and `pyproject.toml`, sets `TZ=Europe/Moscow` (resolvable thanks to `tzdata`) and `LUMIPOD2NS_STATE_PATH=/data/state.json`, creates `/data` owned by the non-root runtime user `lumipod` (uid 1000), switches to that user with `USER lumipod`, and starts the daemon by default. Keep `/data` (or whatever directory holds `state_path`) on a persistent volume so seen-state survives restarts.

## Troubleshooting

- **Vendor session expiry** — codes 800–806 trigger one silent re-login and retry of the same request. If the retry still fails, the poll logs an error and the daemon retries on the backoff schedule; check the credentials if it repeats.
- **Encrypted responses** — vendor response bodies are RSA-enveloped. The service decrypts them with the bundled key constants in `src/lumipod2ns/keys.py`; a decryption failure usually means the vendor changed the format or key, so capture the HTTP status and report it rather than editing config.
- **Nightscout returns 401** — the Nightscout client auto-detects the auth scheme on startup: it tries API v1 (hashed `api-secret` header) and falls back to a v3 JWT obtained with `ns_secret`. On a 401 mid-run it re-detects and retries once. A persistent 401 means `ns_url` or `ns_secret` is wrong.
- **Timezone resolution in containers** — the vendor request headers (`timeZone`, `dstOffset`) and local-time parsing depend on a resolvable IANA timezone. In containers or minimal hosts without `TZ` (or `/etc/localtime` pointing into `zoneinfo`), resolution degrades to UTC and local wall-clock conversion may be off. Set `TZ` in the service environment, e.g. `TZ=Europe/Moscow` (also set in the provided systemd unit and Dockerfile).
- **Duplicate uploads after losing state** — on first run with a fresh or missing `state_path`, the service reconciles against existing Nightscout treatment identifiers (`enteredBy=lumipod-ns-bridge`) before uploading. Backfill is bounded by `backfill_days`.
