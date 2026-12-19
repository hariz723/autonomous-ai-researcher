"""Pydantic v2 DTOs for runtime configuration inspection and threshold overrides."""

from typing import Literal

from pydantic import BaseModel, Field


class RuntimeConfigSummary(BaseModel):
    """Non-secret runtime configuration summary (never exposes API keys or JWT secrets)."""

    env: str
    llm_provider: Literal["ollama", "groq", "hybrid"]
    ollama_default_model: str
    ollama_fast_model: str
    ollama_embedding_model: str
    ollama_embedding_dim: int
    groq_default_model: str
    groq_fast_model: str
    allow_cloud_llm_with_private_docs: bool
    allow_self_approval: bool
    require_approval_for_export: bool
    max_self_correction_iterations: int
    max_hitl_revisions: int
    eval_min_grounding_score: float
    eval_min_completeness_score: float
    eval_min_consistency_score: float
    eval_min_overall_score: float
    eval_max_contradicted_claims: int
    eval_max_unverified_critical: int
    # Populated only for admin callers
    max_upload_size_mb: int | None = None
    reranker_mode: str | None = None
    hitl_approval_timeout_hours: int | None = None
    hitl_auto_expire: bool | None = None
    rate_limit_enabled: bool | None = None
    rate_limit_requests_per_minute: int | None = None
    otel_enabled: bool | None = None
    langfuse_enabled: bool | None = None
    groq_configured: bool | None = None


class ThresholdOverrideRequest(BaseModel):
    """Bounded admin overrides for self-correction, HITL, and evaluation thresholds."""

    max_self_correction_iterations: int | None = Field(default=None, ge=0, le=5)
    max_hitl_revisions: int | None = Field(default=None, ge=0, le=5)
    eval_min_grounding_score: float | None = Field(default=None, ge=0.50, le=1.0)
    eval_min_completeness_score: float | None = Field(default=None, ge=0.50, le=1.0)
    eval_min_consistency_score: float | None = Field(default=None, ge=0.50, le=1.0)
    eval_min_overall_score: float | None = Field(default=None, ge=0.50, le=1.0)
    eval_max_contradicted_claims: int | None = Field(default=None, ge=0, le=5)
    eval_max_unverified_critical: int | None = Field(default=None, ge=0, le=3)
    require_approval_for_export: bool | None = None
