"""Server settings, read only from environment variables."""

import json
from dataclasses import dataclass, field
from typing import Dict, Mapping, Optional

from agent_memory.api.engine import MemoryEngine
from agent_memory.integrations.openai_compat import BudgetTriplet, OpenAICompatibleEmbeddings, OpenAICompatibleLLM

MIN_KEY_LENGTH = 24


class ConfigError(ValueError):
    """The server refuses to start with an unsafe or incomplete configuration."""


@dataclass(frozen=True)
class Settings:
    api_keys: Dict[str, str] = field(repr=False)  # secret key -> tenant id
    db_path: str = "/data/memory.db"
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = field(default="", repr=False)
    embeddings_base_url: str = ""
    embeddings_model: str = ""
    embeddings_api_key: str = field(default="", repr=False)
    max_requests: int = 1000
    max_tokens: int = 500_000
    max_spend_usd: float = 5.0
    usd_per_1k_tokens: float = 0.0
    redact_pii: Optional[str] = None
    block_injections: bool = False
    multi_step: str = "0"
    background: bool = False
    expose_docs: bool = False
    max_body_bytes: int = 1_000_000

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        def get(name: str, default: str = "") -> str:
            return env.get(f"MEMTRELLIS_{name}", default).strip()

        def flag(name: str) -> bool:
            return get(name).lower() in ("1", "true", "yes")

        raw, path = get("API_KEYS"), get("API_KEYS_FILE")
        if path:
            with open(path, encoding="utf-8") as handle:
                raw = handle.read().strip()
        try:
            keys = _parse_keys(raw)
            return cls(
                api_keys=keys,
                db_path=get("DB", "/data/memory.db"),
                llm_base_url=get("LLM_BASE_URL"),
                llm_model=get("LLM_MODEL"),
                llm_api_key=get("LLM_API_KEY"),
                embeddings_base_url=get("EMBEDDINGS_BASE_URL"),
                embeddings_model=get("EMBEDDINGS_MODEL"),
                embeddings_api_key=get("EMBEDDINGS_API_KEY"),
                max_requests=int(get("MAX_REQUESTS", "1000")),
                max_tokens=int(get("MAX_TOKENS", "500000")),
                max_spend_usd=float(get("MAX_SPEND_USD", "5")),
                usd_per_1k_tokens=float(get("USD_PER_1K_TOKENS", "0")),
                redact_pii=get("REDACT_PII") or None,
                block_injections=flag("BLOCK_INJECTIONS"),
                multi_step=get("MULTI_STEP", "0"),
                background=flag("BACKGROUND"),
                expose_docs=flag("EXPOSE_DOCS"),
                max_body_bytes=int(get("MAX_BODY_BYTES", "1000000")),
            )
        except ConfigError:
            raise
        except ValueError as exc:
            raise ConfigError(f"invalid setting: {exc}") from exc


def _parse_keys(raw: str) -> Dict[str, str]:
    """Accepts a JSON object {"key": "tenant"} or "key:tenant,key:tenant". Keys are never echoed in errors."""
    if not raw:
        raise ConfigError("set MEMTRELLIS_API_KEYS (or MEMTRELLIS_API_KEYS_FILE): the server never runs without keys")
    if raw.startswith("{"):
        try:
            pairs = list(json.loads(raw).items())
        except (ValueError, AttributeError) as exc:
            raise ConfigError("API keys JSON is invalid") from exc
    else:
        pairs = [tuple(item.rsplit(":", 1)) if ":" in item else (item, "") for item in raw.split(",") if item.strip()]
    keys: Dict[str, str] = {}
    for key, tenant in pairs:
        key, tenant = str(key).strip(), str(tenant).strip()
        if len(key) < MIN_KEY_LENGTH or not key.isascii():
            raise ConfigError(f"every API key needs at least {MIN_KEY_LENGTH} ASCII characters")
        if not tenant:
            raise ConfigError("every API key needs a tenant id (key:tenant)")
        keys[key] = tenant
    return keys


def build_engine(settings: Settings) -> MemoryEngine:
    """An engine with the configured models. Without model settings it runs fully offline."""
    def budget() -> BudgetTriplet:
        return BudgetTriplet(settings.max_requests, settings.max_tokens, settings.max_spend_usd,
                             usd_per_1k_tokens=settings.usd_per_1k_tokens)

    llm = embeddings = None
    if settings.llm_base_url:
        if not settings.llm_model:
            raise ConfigError("MEMTRELLIS_LLM_MODEL is required with MEMTRELLIS_LLM_BASE_URL")
        llm = OpenAICompatibleLLM(settings.llm_base_url, settings.llm_model, settings.llm_api_key, budget(),
                                  enabled=True)
    if settings.embeddings_base_url:
        if not settings.embeddings_model:
            raise ConfigError("MEMTRELLIS_EMBEDDINGS_MODEL is required with MEMTRELLIS_EMBEDDINGS_BASE_URL")
        embeddings = OpenAICompatibleEmbeddings(settings.embeddings_base_url, settings.embeddings_model,
                                                settings.embeddings_api_key, budget(), enabled=True)
    multi_step = settings.multi_step if settings.multi_step == "auto" else int(settings.multi_step)
    return MemoryEngine(db_path=settings.db_path, llm_provider=llm, embedding_provider=embeddings,
                        redact_pii=settings.redact_pii, block_injections=settings.block_injections,
                        multi_step=multi_step)
