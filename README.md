![GitOps-Docker: Git → GitOps sync → Docker Compose → Traefik on the home server](docs/assets/GitOps-Docker%20mit%20Traefik-Pipeline.png)

# GitOps-Docker

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)

Docker Compose stacks for the home server, deployed as Git stacks by Dockhand.

Each top-level folder is one stack. Dockhand checks out the folder, sets the stack
variables (see [Configuration and secrets](#configuration-and-secrets)) and runs
`docker compose up`. The host itself (Docker, Dockhand, the shared `frontend` network)
is provisioned by Ansible, which is not part of this repository.

> **This repository is public.** Never commit secrets, tokens or personal URLs. They must be put
> into Dockhand stack variables instead.

## Hosts and stacks

| Stack | Host | Purpose | Reachable at |
|---|---|---|---|
| [`traefik/`](traefik/compose.yml) | debian-01, debian-02 | Reverse proxy, Let's Encrypt certificates via Cloudflare DNS challenge | – |
| [`postgres/`](postgres/compose.yaml) | debian-01 | PostgreSQL 18 (TLS) for authentik, Infisical, paperless-ngx and MLflow, plus pgAdmin | `postgres.debian-01.mgmt.home.sauers.link` (pgAdmin), port 5432 |
| [`infiscal/`](infiscal/compose.yml) | debian-01 | Infisical secrets manager | `infiscal.debian-01.{prod,mgmt}.home.sauers.link` |
| [`jellyfin/`](jellyfin/compose.yml) | debian-01 | Media server with hardware transcoding | `streaming.home.sauers.link`, `http://<host-ip>:4444` |
| [`duckdb/`](duckdb/compose.yaml) | debian-01 | DuckDB server (Quack protocol), per-client tokens, databases in `/srv/duckdb/data` | `quack:duckdb.home.sauers.link:443` |
| [`backup/debian-01/`](backup/debian-01/compose.yaml) | debian-01 | Nightly encrypted backups to S3 | – |
| [`authentik/`](authentik/compose.yaml) | debian-02 | Identity provider (SSO/OIDC) | `auth.home.sauers.link` |
| [`nextcloud/`](nextcloud/compose.yaml) | debian-02 | Nextcloud All-in-One | `cloud.home.sauers.link` |
| [`paperless-ngx/`](paperless-ngx/compose.yml) | debian-02 | Document management with Tika/Gotenberg and authentik login | `docs.home.sauers.link` |
| [`mlflow/`](mlflow/compose.yaml) | debian-02 | MLflow tracking and model registry, authentik login, artifacts in SeaweedFS | `mlops.home.sauers.link` |
| [`backup/debian-02/`](backup/debian-02/compose.yaml) | debian-02 | Nightly encrypted backups to S3 | – |

Routes for services that are not containers on the host are defined with the Traefik file provider:

| Route | Host | File |
|---|---|---|
| `agent.home.sauers.link` → Hermes agent on VM vm09 (`10.50.0.19`) | debian-01 | [`traefik/dynamic/debian-01/hermes.yml`](traefik/dynamic/debian-01/hermes.yml) |
| `ical.home.sauers.link` → proxied iCal exports | debian-02 | [`traefik/dynamic/debian-02/ical.yml`](traefik/dynamic/debian-02/ical.yml) |
| `cloud.home.sauers.link` → Nextcloud AIO apache container | debian-02 | [`traefik/dynamic/debian-02/nextcloud.yml`](traefik/dynamic/debian-02/nextcloud.yml) |

### Host-specific stacks

Most stacks run on exactly one host. Two exceptions:

- **`backup/<host>/`**: one stack per host, because each host backs up different directories.
- **`traefik/`**: one stack per host from the same compose file. The stack variable
  `TRAEFIK_HOST` selects `traefik/dynamic/<host>/` as the file-provider directory, so each
  Traefik instance only loads its own routes.

## Networking and Traefik

### Entrypoints

Defined in [`traefik/traefik.yml`](traefik/traefik.yml), bound per VLAN in [`traefik/compose.yml`](traefik/compose.yml):

| Entrypoint | Port | Bound to | Notes |
|---|---|---|---|
| `web` | 80 | PROD, DATA, MGMT | Redirects to `websecure` |
| `websecure` | 443 | PROD, DATA, MGMT | Long read timeout and encoded characters for Nextcloud |
| `streaming` | 4444 | PROD, DATA | Jellyfin |

There is no separate MGMT entrypoint: a router on `websecure` answers on all three addresses,
and the `Host(...)` rule decides which names a service gets.

### Domain names

- `<service>.<host>.<vlan>.home.sauers.link` for host-specific names, `<vlan>` is `prod`, `mgmt` or `data`.
- `<name>.home.sauers.link` for user-facing names; DNS points them at the host that runs the service.

All certificates come from Let's Encrypt via the Cloudflare DNS challenge (resolver `cloudflare`),
so internal-only names get valid certificates too.

### Exposing a container

Containers join the external `frontend` network and carry Traefik labels:

```yaml
services:
  app:
    labels:
      - traefik.enable=true
      - traefik.docker.network=frontend
      - traefik.http.routers.app.rule=Host(`app.debian-02.prod.home.sauers.link`) || Host(`app.home.sauers.link`)
      - traefik.http.routers.app.tls=true
      - traefik.http.routers.app.tls.certresolver=cloudflare
      - traefik.http.routers.app.entrypoints=websecure
      - traefik.http.routers.app.service=app
      - traefik.http.services.app.loadbalancer.server.port=8080
    networks:
      - frontend

networks:
  frontend:
    external: true
```

Services that cannot carry labels (other VMs, containers created by another container,
external upstreams) get a file in `traefik/dynamic/<host>/` instead.

Traefik renders these files as Go templates before parsing them. Secrets can therefore come from
the Traefik container's environment with ``{{ env `VAR` }}`` (see `ical.yml`). The flip side: any
literal `{{`, even in a comment, is parsed as a template and breaks the whole file.

## Configuration and secrets

- Host-specific values and secrets are **Dockhand stack variables**, never files in this repo.
- Each compose file starts with a header comment that names the host and lists its stack
  variables; secrets are marked `(secret)`. Keep this list in sync with the file.
- Required variables use `${VAR:?}`, so a missing value fails the deploy instead of starting
  the service with an empty setting.
- Pin image versions (tag or variable), except where upstream requires `latest`
  (Nextcloud AIO mastercontainer).

## Backups

The `backup/<host>/` stacks run [offen/docker-volume-backup](https://offen.github.io/docker-volume-backup/):

- daily at 03:00 (Europe/Berlin), GPG-encrypted, uploaded to the SeaweedFS S3 bucket under `<host>/`
- kept for 7 days
- containers labelled `docker-volume-backup.stop-during-backup=true` are stopped during the backup
- containers can run commands before the archive is made (`docker-volume-backup.archive-pre`);
  Postgres uses this to write `pg_dumpall`
- failed backups notify `BACKUP_NOTIFICATION_URLS` (shoutrrr), if set

| Data | Covered by |
|---|---|
| Traefik ACME certificates (`/opt/traefik/data`) | `backup/debian-01`, `backup/debian-02` |
| All Postgres databases (`pg_dumpall` in `/opt/postgres/backup`) | `backup/debian-01` |
| Dockhand database (`/opt/dockhand/data`) | `backup/debian-01` (the `ENCRYPTION_KEY` is in Ansible's `secrets.yml`) |
| Jellyfin config (`/srv/jellyfin/config`) | `backup/debian-01` |
| DuckDB databases (`/srv/duckdb/data`, container stopped during backup) | `backup/debian-01` |
| authentik data, certs and templates (`/opt/authentik/...`) | `backup/debian-02` |
| MLflow artifacts (SeaweedFS) | TrueNAS snapshots |
| Nextcloud | not in a backup stack; use the AIO built-in backup |
| paperless-ngx files (`/mnt/paperless-ngx`, TrueNAS mount) | TrueNAS snapshots |
| Redis/Valkey, Jellyfin cache | not backed up, can be recreated |

## Adding a stack

1. Create `<stack>/compose.yaml` with a header comment: purpose, upstream docs, host and stack variables.
2. Pin image versions.
3. For a web UI, add the Traefik labels and the `frontend` network (see above).
4. For a database, create the database and user in Postgres on debian-01 and connect with `sslmode=require`.
5. For persistent data on the host, mount the directory into `backup/<host>/compose.yaml` as
   `/backup/<stack>/<dir>:ro`, and add `docker-volume-backup.stop-during-backup=true` if the
   service writes to it constantly. Use absolute host paths such as `/opt/<stack>/data` for data.
   Relative bind mounts (`./data`) resolve to the stack checkout, not to `/opt/<stack>`: on
   debian-02 that is `/opt/hawser/stacks/<stack>/` (Hawser, the Dockhand agent). Check the real source path with
   `docker inspect <container> --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}'`.
6. Create the Git stack in Dockhand and set the stack variables.
7. Add the stack to the tables in this README.

## Notes

- `infiscal/` is a misspelling of Infisical. The folder and router names stay as they are,
  because the Dockhand stack refers to the path.
- Older stacks use `compose.yml`, newer ones `compose.yaml`. Both work; use `compose.yaml` for new stacks.

## License

[AGPL-3.0](LICENSE)
