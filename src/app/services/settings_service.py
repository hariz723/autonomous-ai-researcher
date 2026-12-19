"""Runtime configuration inspection and admin-bounded threshold override service."""

import contextlib
from typing import Any

from app.cache.coordination import RedisCoordinator
from app.core.config import Settings
from app.db.models.user import User
from app.schemas.settings import RuntimeConfigSummary, ThresholdOverrideRequest

RUNTIME_THRESHOLDS_CACHE_KEY = "settings:runtime_thresholds"


class SettingsService:
    """Provides secret-free runtime config views and admin threshold overrides."""

    def __init__(
        self,
        *,
        settings: Settings,
        redis_coordinator: RedisCoordinator | None = None,
        app_overrides: dict[str, Any] | None = None,
    ) -> None:
        self._settings = settings
        self._redis = redis_coordinator
        self._app_overrides = app_overrides if app_overrides is not None else {}

    async def load_overrides(self) -> dict[str, Any]:
        """Load threshold overrides from Redis if reachable, else in-memory app_overrides."""
        if self._redis is not None:
            try:
                cached = await self._redis.get_cached_json(RUNTIME_THRESHOLDS_CACHE_KEY)
                if isinstance(cached, dict):
                    self._app_overrides.update(cached)
                    return dict(self._app_overrides)
            except Exception:
                pass
        return dict(self._app_overrides)

    async def get_runtime_summary(self, *, actor: User) -> RuntimeConfigSummary:
        """Return safe runtime configuration (extended operational fields for admin only)."""
        overrides = await self.load_overrides()
        s = self._settings
        is_admin = actor.role == "admin"

        return RuntimeConfigSummary(
            env=s.env,
            llm_provider=s.llm_provider,
            ollama_default_model=s.ollama_default_model,
            ollama_fast_model=s.ollama_fast_model,
            ollama_embedding_model=s.ollama_embedding_model,
            ollama_embedding_dim=s.ollama_embedding_dim,
            groq_default_model=s.groq_default_model,
            groq_fast_model=s.groq_fast_model,
            allow_cloud_llm_with_private_docs=s.allow_cloud_llm_with_private_docs,
            allow_self_approval=s.allow_self_approval,
            require_approval_for_export=bool(
                overrides.get("require_approval_for_export", s.require_approval_for_export)
            ),
            max_self_correction_iterations=int(
                overrides.get(
                    "max_self_correction_iterations", s.max_self_correction_iterations
                )
            ),
            max_hitl_revisions=int(
                overrides.get("max_hitl_revisions", s.max_hitl_revisions)
            ),
            eval_min_grounding_score=float(
                overrides.get("eval_min_grounding_score", s.eval_min_grounding_score)
            ),
            eval_min_completeness_score=float(
                overrides.get("eval_min_completeness_score", s.eval_min_completeness_score)
            ),
            eval_min_consistency_score=float(
                overrides.get("eval_min_consistency_score", s.eval_min_consistency_score)
            ),
            eval_min_overall_score=float(
                overrides.get("eval_min_overall_score", s.eval_min_overall_score)
            ),
            eval_max_contradicted_claims=int(
                overrides.get("eval_max_contradicted_claims", s.eval_max_contradicted_claims)
            ),
            eval_max_unverified_critical=int(
                overrides.get("eval_max_unverified_critical", s.eval_max_unverified_critical)
            ),
            max_upload_size_mb=s.max_upload_size_mb if is_admin else None,
            reranker_mode=s.reranker_mode if is_admin else None,
            hitl_approval_timeout_hours=s.hitl_approval_timeout_hours if is_admin else None,
            hitl_auto_expire=s.hitl_auto_expire if is_admin else None,
            rate_limit_enabled=s.rate_limit_enabled if is_admin else None,
            rate_limit_requests_per_minute=(
                s.rate_limit_requests_per_minute if is_admin else None
            ),
            otel_enabled=s.otel_enabled if is_admin else None,
            langfuse_enabled=s.langfuse_enabled if is_admin else None,
            groq_configured=bool(s.groq_api_key and s.groq_api_key.get_secret_value().strip())
            if is_admin
            else None,
        )

    async def update_thresholds(
        self,
        *,
        actor: User,
        payload: ThresholdOverrideRequest,
    ) -> RuntimeConfigSummary:
        """Persist bounded admin threshold overrides to app.state and Redis."""
        updates = payload.model_dump(exclude_none=True)
        merged = await self.load_overrides()
        merged.update(updates)
        self._app_overrides.clear()
        self._app_overrides.update(merged)
        if self._redis is not None:
            with contextlib.suppress(Exception):
                await self._redis.set_cached_json(
                    RUNTIME_THRESHOLDS_CACHE_KEY,
                    merged,
                    ttl_seconds=86400 * 30,
                )
        return await self.get_runtime_summary(actor=actor)
