# Docker

**Docker Hub:** <https://hub.docker.com/r/bmaged23/memtrellis> · **GitHub registry:** `ghcr.io/bmaged23/memtrellis`

| | |
|---|---|
| Tags | `0.1.0`, `latest` |
| Platform | `linux/amd64` |
| Size | about 330 MB unpacked (about 88 MB to download) |
| User | non-root |
| Data | volume at `/data` |
| Port | 8000 |
| Models | none included |

## Run the published image

```bash
KEY=$(python3 -c "import secrets;print(secrets.token_urlsafe(32))")
docker run -d --name memtrellis -p 127.0.0.1:8000:8000 \
  -e MEMTRELLIS_API_KEYS="$KEY:my-tenant" -v memtrellis-data:/data \
  bmaged23/memtrellis:0.1.0
curl http://127.0.0.1:8000/health
```

## Build and run from this repository

```bash
cp .env.example .env        # set MEMTRELLIS_API_KEYS
docker compose up --build
```

The [compose file](../compose.yaml) publishes the port to your machine only, uses a read-only file system, drops all
capabilities and forbids gaining privileges.

## Restore and upgrade

Back up while the service runs:

```bash
# back up while running, and copy the file to this folder
docker exec memtrellis python -c "from agent_memory.reliability import backup_database as b; b('/data/memory.db', '/data/backup.db')"
docker cp memtrellis:/data/backup.db ./backup.db
```

Restore that copy:

```bash
# restore the copy
docker stop memtrellis
docker cp ./backup.db memtrellis:/data/backup.db
docker run --rm -v memtrellis-data:/data bmaged23/memtrellis:0.1.0 \
  python -c "import os; from agent_memory.reliability import backup_database as b; b('/data/backup.db', '/data/memory.db'); os.remove('/data/backup.db')"
docker start memtrellis
```

Anything deleted **after** a backup comes back when you restore it, so delete it again before serving requests.

**Upgrading:** back up, `docker pull` the new tag, remove the old container (`docker rm -f memtrellis`) and start the
new tag with the **same volume and API keys**. With Compose, change the tag and run `docker compose up -d`. There is no
database migration tool before 1.0, so read the release notes first.

## Files
| File | Purpose |
|---|---|
| [`../Dockerfile`](../Dockerfile) | Two-stage build (at the root, where Docker expects it) |
| [`constraints.txt`](constraints.txt) | Pinned versions installed in the image |
| [`dockerhub-overview.md`](dockerhub-overview.md) | Text of the Docker Hub page |

Settings, endpoints and production caveats (TLS, rate limits, one container per volume): [HTTP API](../docs/api/README.md).
How images are published: [CI/CD](../docs/ci-cd/README.md).
