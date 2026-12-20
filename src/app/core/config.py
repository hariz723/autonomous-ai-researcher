"""Application configuration loaded and validated from environment variables."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime configuration for the FastAPI backend and worker services."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "autonomous-ai-researcher"
    app_version: str = "0.1.0"
    api_v1_prefix: str = "/api/v1"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    expose_docs: bool = True

    # Persistence & Messaging
    database_url: str = "postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/researcher"
    database_readonly_url: str | None = None
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_max_overflow: int = Field(default=10, ge=0, le=100)
    redis_url: str = "redis://localhost:6379/0"
    redis_status_ttl_seconds: int = Field(default=86400, ge=60, le=604800)
    redis_lock_ttl_seconds: int = Field(default=120, ge=10, le=3600)
    qdrant_url: str = "http://localhost:6333"
    qdrant_chunks_collection: str = "document_chunks"
    qdrant_knowledge_collection: str = "knowledge_entries"
    ensure_qdrant_on_startup: bool = False
    crewai_storage_dir: str = "data/crewai"

    # Local Ollama Inference & Embeddings
    ollama_base_url: str = "http://localhost:11434"
    ollama_default_model: str = "qwen3.5:latest"
    ollama_fast_model: str = "qwen3.5:4b"
    ollama_embedding_model: str = "nomic-embed-text"
    ollama_embedding_dim: int = Field(default=768, ge=64, le=8192)
    ollama_required_for_ready: bool = False
    health_probe_timeout_seconds: float = Field(default=2.0, gt=0.1, le=30.0)

    # Multi-Provider LLM Routing (Ollama + Groq API) & Quality Thresholds
    llm_provider: Literal["ollama", "groq", "hybrid"] = "ollama"
    allow_cloud_llm_with_private_docs: bool = False
    groq_api_key: SecretStr | None = None
    groq_default_model: str = "llama-3.3-70b-versatile"
    groq_fast_model: str = "llama-3.1-8b-instant"
    groq_max_rpm: int = Field(default=30, ge=1, le=1000)
    planner_llm_provider: Literal["ollama", "groq"] | None = None
    researcher_llm_provider: Literal["ollama", "groq"] | None = None
    synthesizer_llm_provider: Literal["ollama", "groq"] | None = None
    evaluator_llm_provider: Literal["ollama", "groq"] | None = None

    max_self_correction_iterations: int = Field(default=2, ge=0, le=5)
    max_hitl_revisions: int = Field(default=2, ge=0, le=5)
    eval_min_grounding_score: float = Field(default=0.80, ge=0.0, le=1.0)
    eval_min_completeness_score: float = Field(default=0.75, ge=0.0, le=1.0)
    eval_min_consistency_score: float = Field(default=0.85, ge=0.0, le=1.0)
    eval_min_overall_score: float = Field(default=0.80, ge=0.0, le=1.0)
    eval_max_contradicted_claims: int = Field(default=0, ge=0, le=5)
    eval_max_unverified_critical: int = Field(default=0, ge=0, le=3)
    hitl_approval_timeout_hours: int = Field(default=72, ge=1, le=720)
    hitl_auto_expire: bool = False

    # Security & Authentication
    auth_mode: Literal["jwt", "local_single_user"] = "jwt"
    jwt_secret_key: SecretStr = SecretStr(
        "dev-only-secret-key-change-before-production-32chars"
    )
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=30, ge=5, le=1440)
    refresh_token_expire_days: int = Field(default=7, ge=1, le=90)
    allow_self_registration: bool = True
    allow_self_approval: bool = True
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://localhost:3000"]
    )

    # Observability
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = ""
    langfuse_enabled: bool = False
    langfuse_host: str = ""
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None

    # Tools, Storage & MCP Integration
    local_storage_dir: str = "data/uploads"
    mcp_internal_token: SecretStr = SecretStr("dev-mcp-internal-token-change-in-production")
    mcp_doc_token_secret: SecretStr = SecretStr("dev-mcp-doc-hmac-secret-change-in-production")
    mcp_external_url: str = "http://localhost:8101/mcp"
    mcp_documents_url: str = "http://localhost:8102/mcp"
    mcp_tool_timeout_seconds: float = Field(default=20.0, gt=1.0, le=120.0)
    searxng_url: str = ""
    tavily_api_key: SecretStr | None = None
    serper_api_key: SecretStr | None = None
    web_fetch_max_bytes: int = Field(default=2_097_152, ge=1024, le=10_485_760)
    web_fetch_timeout_seconds: float = Field(default=15.0, gt=1.0, le=60.0)
    external_domain_allowlist: list[str] = Field(default_factory=list)
    external_domain_blocklist: list[str] = Field(default_factory=list)
    python_sandbox_timeout_seconds: int = Field(default=15, ge=1, le=60)
    python_sandbox_memory_mb: int = Field(default=512, ge=64, le=2048)

    # RAG Ingestion & Retrieval (Layer 06)
    storage_backend: Literal["local"] = "local"
    max_upload_size_mb: int = Field(default=50, ge=1, le=200)
    max_ingest_pages: int = Field(default=1000, ge=1, le=10000)
    embed_batch_size: int = Field(default=32, ge=1, le=256)
    rag_chunk_size_tokens: int = Field(default=512, ge=128, le=1024)
    rag_chunk_overlap_tokens: int = Field(default=80, ge=0, le=256)
    rag_min_chunk_chars: int = Field(default=60, ge=20, le=200)
    rag_max_chunks_per_doc: int = Field(default=5000, ge=100, le=20000)
    rag_min_score: float = Field(default=0.35, ge=0.0, le=1.0)
    rag_fallback_min_score: float = Field(default=0.20, ge=0.0, le=1.0)
    rag_expand_neighbors: bool = True
    max_rag_context_tokens: int = Field(default=4000, ge=256, le=32000)
    reranker_mode: Literal["composite", "cross_encoder"] = "composite"
    verify_embedding_dim_on_startup: bool = False

    # FastAPI Export, SSE & Rate Limiting (Layer 08)
    require_approval_for_export: bool = True
    sse_keepalive_seconds: int = Field(default=15, ge=5, le=60)
    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = Field(default=120, ge=10, le=5000)
    rate_limit_ip_requests_per_minute: int = Field(default=60, ge=5, le=2000)

    @field_validator("groq_api_key", "tavily_api_key", "serper_api_key", mode="before")
    @classmethod
    def _empty_secret_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        """Reject insecure authentication or missing Groq API key configurations."""
        uses_groq = self.llm_provider == "groq" or any(
            p == "groq"
            for p in (
                self.planner_llm_provider,
                self.researcher_llm_provider,
                self.synthesizer_llm_provider,
                self.evaluator_llm_provider,
            )
        )
        if uses_groq:
            key = self.groq_api_key.get_secret_value().strip() if self.groq_api_key else ""
            if not key:
                raise ValueError("GROQ_API_KEY is required when Groq LLM provider is enabled.")

        if self.env == "production":
            if self.auth_mode != "jwt":
                raise ValueError("AUTH_MODE must be 'jwt' when ENV=production.")
            secret = self.jwt_secret_key.get_secret_value()
            if len(secret) < 32 or "change-before-production" in secret or "dev-only" in secret:
                raise ValueError(
                    "JWT_SECRET_KEY must be a non-default secret of at least 32 characters."
                )
        return self


def validate_deployment_secrets(settings: Settings) -> None:
    """Enforce container-level non-default MCP and runtime secrets in production."""
    if settings.env != "production":
        return
    mcp_tok = settings.mcp_internal_token.get_secret_value()
    mcp_hmac = settings.mcp_doc_token_secret.get_secret_value()
    if "change-in-production" in mcp_tok or "change-in-production" in mcp_hmac:
        raise ValueError(
            "MCP_INTERNAL_TOKEN and MCP_DOC_TOKEN_SECRET must be rotated in production."
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
