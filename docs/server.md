# HTTP service

An optional web API over the memory engine, for applications in any language. The core library does not need it.

## Run with Docker

```bash
cp .env.example .env
python -c "import secrets;print(secrets.token_urlsafe(32))"     # make a key
# in .env:  MEMTRELLIS_API_KEYS=<that key>:my-tenant
docker compose up --build
curl http://127.0.0.1:8000/health
```

Without Docker: `pip install '.[server,fast]'`, set the variables, then `python -m agent_memory.server`.

## Trust model

**Server-to-server only.** An API key stands for one *tenant*; your backend is trusted to say which of its users and
projects a request concerns. Never give a key to end users or browsers. Requests cannot name a tenant.

## Endpoints

All except `/health` need `Authorization: Bearer <key>`.

| Method and path | Body or query | Does |
|---|---|---|
| `GET /health` | | Liveness |
| `POST /v1/messages` | `user_id, conversation_id, role, content`; optional `project_id, idempotency_key, created_at` | Stores a message (`user`, `assistant` or `tool`) |
| `POST /v1/context` | `user_id, conversation_id`; optional `query, project_id, system_instruction` | Token-bounded prompt with memory |
| `POST /v1/retrieve` | `user_id, query`; optional `project_id` | Facts, summaries or original messages |
| `GET /v1/facts` | optional `project_id` | Current facts |
| `POST /v1/facts` | `user_id, entity, attribute, value, source_event_ids`; optional `status, project_id` | Records a fact you determined |
| `POST /v1/conversations/{id}/close` | `user_id`; optional `project_id` | Indexes the rest of a conversation |
| `DELETE /v1/messages/{event_id}` | `?user_id=`; optional `project_id` | Deletes a message and what was derived from it |

Errors: `400` invalid value, `401` bad key, `403` conversation of another project, `404` not in your scope,
`413` too large, `422` wrong or unexpected field.

## Settings (environment variables, prefix `MEMTRELLIS_`)

| Variable | Default | Meaning |
|---|---|---|
| `API_KEYS` or `API_KEYS_FILE` | required | `key:tenant,...` or JSON `{"key": "tenant"}`; keys of 24+ characters |
| `DB` | `/data/memory.db` | SQLite file |
| `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | none | OpenAI-compatible chat model. **Spends tokens** |
| `EMBEDDINGS_BASE_URL`, `EMBEDDINGS_MODEL`, `EMBEDDINGS_API_KEY` | none | OpenAI-compatible embeddings; otherwise keyword search |
| `MAX_REQUESTS`, `MAX_TOKENS`, `MAX_SPEND_USD`, `USD_PER_1K_TOKENS` | 1000, 500000, 5, 0 | Spend limits per model, **per server run** (reset on restart). Raise for real use |
| `REDACT_PII` | off | `prompt` or `ingest` |
| `BLOCK_INJECTIONS` | false | Withhold suspected injections |
| `MULTI_STEP` | 0 | Number or `auto` |
| `BACKGROUND` | false | Index in the background (reads may lag behind writes) |
| `EXPOSE_DOCS` | false | Serve `/docs` without authentication |
| `MAX_BODY_BYTES` | 1000000 | Request size limit |
| `HOST`, `PORT` | 127.0.0.1, 8000 (image: 0.0.0.0) | Listen address |

## Before production

Not provided by this service: **TLS** (put a reverse proxy in front), **rate limiting**, per-user authentication,
key rotation without a restart, metrics, schema migrations, or more than one worker/replica. Back up the `/data`
volume ([operator playbook](operator-playbook.md)). Long-term-store promotion and the adaptive retriever are not exposed.

## What was tested

2026-11-28, image of about 330 MB on Docker Desktop, run with the compose hardening (non-root, read-only file system,
no capabilities): 15 API, isolation and limit checks; 300 sequential writes (median 17 ms, p95 27 ms, offline, one
machine); 200 concurrent mixed requests without errors; data and deletion across a restart; and a live model run
(Groq `openai/gpt-oss-120b`) for fact extraction, update and summaries. **Not tested:** an embeddings endpoint, long
running load, TLS or a reverse proxy, other CPU architectures.
