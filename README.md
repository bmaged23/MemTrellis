<div align="center">

<img src="docs/assets/hero.svg" alt="MemTrellis: a long- and short-term memory layer for AI agents." width="100%">

[![CI](https://github.com/bmaged23/MemTrellis/actions/workflows/ci.yml/badge.svg)](https://github.com/bmaged23/MemTrellis/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/bmaged23/MemTrellis?include_prereleases&sort=semver)](https://github.com/bmaged23/MemTrellis/releases)
[![Docker Hub](https://img.shields.io/docker/pulls/bmaged23/memtrellis?logo=docker&label=Docker%20Hub)](https://hub.docker.com/r/bmaged23/memtrellis)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Quick start](#-quick-start) · [How it works](#-how-it-works) · [HTTP API](#-http-api) · [Docker](#-docker) ·
[Evaluation](#-evaluation) · [Security](#-security) · [Documentation](#-documentation)

</div>

**MemTrellis is a long- and short-term memory layer for AI agents.** Language models forget; MemTrellis keeps every message in a
tamper-evident ledger, turns it into current **facts** and searchable **summaries**, and hands your model the right
part of that memory, including the **exact original words**, inside a token budget. Use it as a Python library or as a
Docker service. The core has **no required dependencies** and runs fully offline; any language model or embedding model
can be plugged in.

> **Status: alpha (`0.1.0`).** The API may change before 1.0. See [what works and what does not](docs/project-status.md).

## ✨ Highlights

| | Feature | What you get |
|---|---|---|
| 🧾 | **The original words are kept** | An append-only, hash-chained ledger is the source of truth |
| 🎯 | **Planned retrieval** | Each question gets facts, summaries or the exact messages |
| 🔁 | **Facts that stay current** | Updates replace old values; tentative claims never overwrite confirmed ones |
| 🛡️ | **Memory is untrusted data** | Escaped and never sent as instructions; optional personal-data redaction |
| 🗑️ | **Deletion that follows through** | A deleted message also leaves summaries and derived facts |
| 🔌 | **Bring any model** | Small interfaces; OpenAI-compatible and Hugging Face adapters included |

## 🧠 How it works

<img src="docs/assets/workflow.svg" alt="Write path: message, event ledger, episodes and facts, SQLite. Read path: question, planner, facts, summaries or exact messages, prompt." width="100%">

<img src="docs/assets/query-planner.svg" alt="The planner routes each kind of question to facts, summaries or original messages." width="100%">

| Your question needs | MemTrellis retrieves |
|---|---|
| a current value or decision | **facts** |
| an overview, history or reasons | **summaries** of the most relevant episodes |
| exact wording, commands, numbers | the **original messages**, with date and speaker |
| a chain of linked facts (`multi_step="auto"`) | one **extra search round** from what was found |

📖 **Read more:** [Architecture overview](docs/architecture/overview.md) · [Source code map](src/agent_memory/README.md)

## 🚀 Quick start

### Run the service with Docker

```bash
KEY=$(python3 -c "import secrets;print(secrets.token_urlsafe(32))")
docker run -d --name memtrellis -p 127.0.0.1:8000:8000 \
  -e MEMTRELLIS_API_KEYS="$KEY:my-tenant" -v memtrellis-data:/data \
  bmaged23/memtrellis:0.1.0
```

Wait a few seconds, check it, then store a message and ask for it back:

```bash
curl http://127.0.0.1:8000/health

curl -X POST http://127.0.0.1:8000/v1/messages -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"user_id":"alice","conversation_id":"c1","role":"user","content":"We deploy billing to PostgreSQL 16."}'

curl -X POST http://127.0.0.1:8000/v1/context -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"user_id":"alice","conversation_id":"c2","query":"what exactly did I say about billing?"}'
```

The last call returns the prompt to send to your model, with your original sentence inside it.

### Or use it as a Python library

```bash
git clone https://github.com/bmaged23/MemTrellis && cd MemTrellis
pip install .                     # not on PyPI yet
python -m agent_memory smoke
```

```python
import asyncio
from agent_memory.api.engine import MemoryEngine

async def main():
    engine = MemoryEngine(db_path="memory.db")          # ":memory:" for tests
    engine.ingest("acme", "alice", "conv-1", "user", "We deploy billing to PostgreSQL 16.")
    await engine.close_episodes("acme")                 # index the last partial episode
    messages, manifest = await engine.build_context("acme", "conv-2", query="what exactly did I say about billing?")
    print(messages, manifest.used_tokens, "/", manifest.total_budget)
    engine.close()

asyncio.run(main())
```

**Add models** to get automatic facts, written summaries and semantic search (cloud calls **spend tokens** and stay off
until you enable them):

```python
import os

from agent_memory.api.engine import MemoryEngine
from agent_memory.integrations.hf_embeddings import HuggingFaceEmbeddings      # pip install '.[hf]'
from agent_memory.integrations.openai_compat import BudgetTriplet, OpenAICompatibleLLM

llm = OpenAICompatibleLLM("https://api.groq.com/openai/v1", "qwen/qwen3.8-27b", os.environ["GROQ_API_KEY"],
                          BudgetTriplet(max_requests=1000, max_tokens=500_000, max_estimated_spend_usd=5.0),
                          enabled=True)
engine = MemoryEngine(db_path="memory.db", llm_provider=llm, embedding_provider=HuggingFaceEmbeddings())
```

📖 **Read more:** [Usage guide](docs/guides/usage-guide.md) · [Runnable examples](examples/README.md)

## 🌐 HTTP API

Use MemTrellis from any language. Each API key is locked to one tenant.

| Method and path | Purpose |
|---|---|
| `GET /health` | Check that the service is running (no key needed) |
| `POST /v1/messages` | Store a message |
| `POST /v1/context` | Get a prompt with memory, within a token budget |
| `POST /v1/retrieve` | Get facts, summaries or original messages |
| `GET` · `POST /v1/facts` | Read or record facts |
| `POST /v1/conversations/{id}/close` | Index the rest of a conversation |
| `DELETE /v1/messages/{event_id}` | Delete a message and what was derived from it |

It is a **server-to-server** API: add your own TLS and rate limiting, and never give keys to end users.

📖 **Read more:** [HTTP API reference](docs/api/README.md)

## 🐳 Docker

**Image:** [**hub.docker.com/r/bmaged23/memtrellis**](https://hub.docker.com/r/bmaged23/memtrellis) ·
also `ghcr.io/bmaged23/memtrellis`

```bash
docker pull bmaged23/memtrellis:0.1.0
cp .env.example .env && docker compose up --build        # or build it from this repository
```

Runs as a non-root user; the compose file adds a read-only file system and no extra privileges. No models are inside
the image.

📖 **Read more:** [Docker guide](docker/README.md)

## 📊 Evaluation

Measured with this project's own scripts; every number below has its raw result file in the repository.
**These are not official benchmark scores.**

### 1. Finding the right conversations

<img src="docs/assets/chart-session-retrieval.svg" alt="All correct sessions in the top 5: BM25 81.9%, hybrid 88.7%, embeddings 92.1%." width="100%">

### 2. Putting the evidence in front of the model

<img src="docs/assets/chart-evidence-selection.svg" alt="All evidence messages selected: earlier default 65.1%, ten messages 80.6%, current default 84.9%." width="100%">

### 3. Questions that need linked facts

<img src="docs/assets/chart-linked-facts.svg" alt="Linked facts: never 38.8%, always 52.9%, auto 49.4%. Conversations: never 84.9%, always 76.7%, auto 83.7%." width="100%">

### Summary

| What was tested | Result | Size of test | Raw results |
|---|---|---|---|
| All correct sessions in top 5 (LongMemEval-S) | **92.1%** with embeddings, 81.9% keyword | 470 questions | [json](evaluation/results/retrieval/longmemeval-sessions.json) |
| All evidence messages selected | 65.1% → **84.9%** | 278 held-out | [json](evaluation/results/retrieval/longmemeval-evidence-selection.json) |
| Answers from original messages | **39 of 44** correct (36 with earlier settings; difference not significant) | 44 questions | [json](evaluation/results/answers/longmemeval-retrieval-settings-comparison.json) |
| Linked facts, planner decides | 38.8% → **49.4%** | 85 questions | [json](evaluation/results/linked-facts/multi-step-planner-switch.json) |
| Chained facts, single search (MemoryAgentBench) | 56% → 17% as facts grow, **a known weakness** | 400 questions | [json](evaluation/results/linked-facts/memoryagentbench-conflicts.json) |
| Search over 10,000 stored vectors | about **40 ms** with numpy | synthetic | [details](docs/guides/usage-guide.md#10-embeddings-are-optional) |

Embedding model: `Qwen3-Embedding-0.6B`. Not yet measured: answers from summaries, and quality in languages other than
English.

📖 **Read more:** [**Evaluation hub: methods, all results, how to reproduce**](evaluation/README.md)

## 🔒 Security

- Retrieved memory is sent as escaped, **untrusted data**, never as a system instruction.
- Every read is scoped by tenant; `engine.session(...)` locks a handle to one tenant and project.
- Optional redaction (`redact_pii`) and blocking of suspected prompt injections.
- Injection and personal-data detection are **limited** and not a complete defense; authentication is your job.

📖 **Read more:** [Security in the guide](docs/guides/usage-guide.md#8-security) ·
[Threat model](docs/design/threat-model.md) · [Reporting a vulnerability](SECURITY.md)

## 🔄 CI/CD

<img src="docs/assets/ci-cd-pipeline.svg" alt="Push, test, check, build, and publish only on version tags." width="100%">

GitHub Actions tests every change. A version tag publishes a GitHub Release and the container images.

📖 **Read more:** [CI/CD and releasing](docs/ci-cd/README.md)

## 🗂️ Project structure

```text
MemTrellis/
├── src/agent_memory/     the library and HTTP service        → src/agent_memory/README.md
├── examples/             runnable, offline examples          → examples/README.md
├── evaluation/           benchmark scripts, data, results    → evaluation/README.md
├── tests/                test suite, grouped by area         → tests/README.md
├── docs/                 guides, API, design, history        → docs/README.md
├── docker/               image notes and pinned versions     → docker/README.md
├── schemas/              JSON schemas and examples
├── tools/                repository checks and diagrams
├── Dockerfile · compose.yaml · pyproject.toml
└── .github/workflows/    CI and release pipelines
```

## 📚 Documentation

| If you want to… | Read |
|---|---|
| Use the library | [Usage guide](docs/guides/usage-guide.md) |
| Call it over HTTP | [HTTP API](docs/api/README.md) |
| Run and back it up | [Operations](docs/guides/operations.md) · [Migration](docs/guides/migration.md) |
| Understand the design | [Overview](docs/architecture/overview.md) · [Design documents](docs/README.md#design-documents) |
| Know its limits | [Project status](docs/project-status.md) |
| Everything | [**Documentation index**](docs/README.md) |

## ⚠️ Known limits

- Run **one process per worker**; threads sharing one interpreter degraded sharply in measurements.
- Search compares the query with every stored vector; there is no approximate-nearest-neighbour index.
- The long-term store, adaptive retriever and index outbox are tested components that you connect yourself.
- No schema migration tool before 1.0.

## 🤝 Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

```bash
pip install -e '.[dev,server]' && pytest
```

## 📄 License

[MIT](LICENSE) © 2026 Bola Nessim · [Third-party notices](NOTICE.md) · [Changelog](CHANGELOG.md)
