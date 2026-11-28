# MemTrellis

**A long- and short-term memory layer for AI agents**, as a service. It stores every message, keeps current facts and conversation summaries, and returns the
right part of that memory as a token-bounded prompt, through a small HTTP API.

**Status: alpha (0.1.0).** The API may change before 1.0.

## Quick start

```bash
# 1. make an API key (24+ characters)
KEY=$(python3 -c "import secrets;print(secrets.token_urlsafe(32))")

# 2. start the service, reachable from this machine only
docker run -d --name memtrellis -p 127.0.0.1:8000:8000 \
  -e MEMTRELLIS_API_KEYS="$KEY:my-tenant" \
  -v memtrellis-data:/data \
  bmaged23/memtrellis:0.1.0

# 3. wait a few seconds, then check it
curl http://127.0.0.1:8000/health
```

Store a message and ask for it back:

```bash
curl -X POST http://127.0.0.1:8000/v1/messages -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"user_id":"alice","conversation_id":"c1","role":"user","content":"We deploy billing to PostgreSQL 16."}'

curl -X POST http://127.0.0.1:8000/v1/context -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"user_id":"alice","conversation_id":"c2","query":"what exactly did I say about billing?"}'
```

## Models are optional

Without a model it runs offline: keyword search (BM25), and original text as summaries. Point it at any
OpenAI-compatible endpoint to get automatic facts, model summaries and embedding search (**this spends tokens**):

```bash
  -e MEMTRELLIS_LLM_BASE_URL=https://your-provider/v1 \
  -e MEMTRELLIS_LLM_MODEL=your-chat-model \
  -e MEMTRELLIS_LLM_API_KEY=... \
  -e MEMTRELLIS_EMBEDDINGS_BASE_URL=https://your-provider/v1 \
  -e MEMTRELLIS_EMBEDDINGS_MODEL=your-embedding-model \
  -e MEMTRELLIS_EMBEDDINGS_API_KEY=...
```

Spending is capped per server run (`MEMTRELLIS_MAX_REQUESTS`, `_MAX_TOKENS`, `_MAX_SPEND_USD`).

## Endpoints

| Method and path | Purpose |
|---|---|
| `GET /health` | Liveness |
| `POST /v1/messages` | Store a message |
| `POST /v1/context` | Prompt with memory, within a token budget |
| `POST /v1/retrieve` | Facts, summaries or original messages |
| `GET` / `POST /v1/facts` | Read or record facts |
| `POST /v1/conversations/{id}/close` | Index the rest of a conversation |
| `DELETE /v1/messages/{event_id}` | Delete a message and what was derived from it |

Full request and settings reference: [HTTP service documentation](https://github.com/bmaged23/MemTrellis/blob/main/docs/api/README.md).

## Read before production

- **Server-to-server only.** An API key stands for one tenant; your backend is trusted to name the user. Never give a
  key to end users or browsers.
- **Not included:** TLS (use a reverse proxy), rate limiting, per-user authentication.
- Run **one container** per data volume; back up the `/data` volume.
- Retrieved memory is sent as untrusted data, but prompt-injection and personal-data detection are limited and not a
  complete defense.

## Image

- Tags: `0.1.0`, `latest` (currently the same image). Platform: `linux/amd64`.
- Built and tested by GitHub Actions; also published as `ghcr.io/bmaged23/memtrellis:0.1.0`.
- Runs as a non-root user. No models are included.
- Tested with an offline setup and with one hosted chat model; an embeddings endpoint has not been tested in the
  container.

## Links

[Source code](https://github.com/bmaged23/MemTrellis) · [Release notes](https://github.com/bmaged23/MemTrellis/releases) ·
[Measured results and open gaps](https://github.com/bmaged23/MemTrellis/blob/main/docs/project-status.md) ·
MIT license
