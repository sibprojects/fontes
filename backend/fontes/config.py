from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://fontes:fontes@localhost:25432/fontes"
    rabbitmq_url: str = "amqp://fontes:fontes@localhost:25672/"
    health_check_timeout: float = 3.0
    storage_dir: Path = Path("./data/uploads")
    max_upload_bytes: int = 20 * 1024 * 1024
    amqp_prefix: str = "fontes"
    ingest_max_attempts: int = 3
    ingest_retry_delay_ms: int = 5000
    worker_prefetch: int = 1
    publish_timeout_seconds: float = 3.0
    # Fixed by migration 0002; a different model dimension needs a new migration.
    embedding_dimension: int = 1024
    ollama_url: str = "http://localhost:11434"
    embedding_model: str = "bge-m3"
    embed_batch_size: int = 16
    ollama_timeout_seconds: float = 120.0
    url_fetch_timeout_seconds: float = 20.0
    url_fetch_deadline_seconds: float = 60.0
    chunk_max_chars: int = 1500
    chunk_overlap_chars: int = 200
    chunk_min_chars: int = 300
    chat_model: str = "qwen2.5:7b"
    llm_timeout_seconds: float = 300.0
    # Always sent: Ollama's default context window would silently cut the sources off.
    llm_num_ctx: int = 8192
    llm_temperature: float = 0.1
    # The longest answer; a longer one is reported as cut off, not stored.
    llm_max_tokens: int = 1024
    ask_top_k: int = 6
    # Cosine similarity; chunks below it are not relevant enough to answer from.
    ask_min_score: float = 0.45
    question_max_chars: int = 2000
    # How many earlier turns a follow-up question brings along (0: linked, but not used).
    ask_follow_up_turns: int = Field(2, ge=0, le=5)
    # "claude" sends the question and the retrieved excerpts to Anthropic's API; embeddings
    # stay on Ollama either way.
    llm_provider: Literal["ollama", "claude"] = "ollama"
    anthropic_api_key: SecretStr | None = None
    claude_model: str = "claude-opus-5-5"
    claude_effort: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    claude_max_tokens: int = 8000
    # A public read-only demo: documents cannot change, history is not shared.
    demo_mode: bool = False
    # Per visitor (by IP, in memory) and for the whole demo per UTC day.
    demo_ip_per_minute: int = Field(10, ge=1)
    demo_ip_per_day: int = Field(60, ge=1)
    demo_daily_questions: int = Field(300, ge=1)
    # Questions older than this are deleted, so a visitor's text does not stay on the server.
    demo_retention_days: int = Field(7, ge=1)

    @model_validator(mode="after")
    def _claude_has_a_key(self) -> Self:
        key = self.anthropic_api_key
        if self.llm_provider == "claude" and (key is None or not key.get_secret_value().strip()):
            raise ValueError("LLM_PROVIDER=claude needs ANTHROPIC_API_KEY")
        return self

    @model_validator(mode="after")
    def _demo_runs_on_claude(self) -> Self:
        if self.demo_mode and self.llm_provider != "claude":
            raise ValueError("DEMO_MODE needs LLM_PROVIDER=claude")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
