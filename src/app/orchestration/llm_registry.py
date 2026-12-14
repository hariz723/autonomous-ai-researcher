"""Multi-provider LLM routing registry supporting local Ollama and Groq Cloud API."""

from dataclasses import dataclass
from typing import Any, Literal

import structlog
from crewai import LLM

from app.core.config import Settings
from app.core.exceptions import ForbiddenError, ValidationAppError

logger = structlog.get_logger(__name__)

ProviderName = Literal["ollama", "groq"]
ProviderRequest = Literal["default", "ollama", "groq"]
ModelTier = Literal["default", "fast"]
LogicalRole = Literal[
    "planner",
    "research_lead",
    "web_search",
    "doc_analysis",
    "rag_retrieval",
    "technical_analyst",
    "data_analyst",
    "fact_checker",
    "content_generator",
    "reviewer",
    "report_generator",
]

_ROLE_GROUP_AND_TIER: dict[LogicalRole, tuple[str, ModelTier]] = {
    "planner": ("planner", "default"),
    "research_lead": ("researcher", "default"),
    "web_search": ("researcher", "fast"),
    "doc_analysis": ("researcher", "fast"),
    "rag_retrieval": ("researcher", "fast"),
    "technical_analyst": ("researcher", "default"),
    "data_analyst": ("researcher", "fast"),
    "fact_checker": ("evaluator", "default"),
    "content_generator": ("synthesizer", "default"),
    "reviewer": ("evaluator", "default"),
    "report_generator": ("synthesizer", "default"),
}


@dataclass(frozen=True)
class ResolvedModelSpec:
    """Resolved provider and model string for an agent role (free of raw secrets)."""

    role: LogicalRole
    provider: ProviderName
    model_name: str
    crewai_model: str


class LLMModelRegistry:
    """Resolves per-role CrewAI LLM instances across Ollama and Groq with privacy guards."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def resolve_provider(
        self,
        role: LogicalRole,
        *,
        requested_provider: ProviderRequest = "default",
        has_private_docs: bool = False,
    ) -> ProviderName:
        """Determine the concrete provider for a role while enforcing private-doc rules."""
        if requested_provider in ("ollama", "groq"):
            provider: ProviderName = requested_provider
        elif self._settings.llm_provider == "hybrid":
            provider = self._hybrid_provider_for_role(role)
        elif self._settings.llm_provider == "groq":
            provider = "groq"
        else:
            provider = "ollama"

        if (
            provider == "groq"
            and has_private_docs
            and not self._settings.allow_cloud_llm_with_private_docs
        ):
            raise ForbiddenError(
                "Cloud Groq LLM inference is blocked when private documents are attached "
                "(set ALLOW_CLOUD_LLM_WITH_PRIVATE_DOCS=true to override)."
            )

        if provider == "groq":
            key = (
                self._settings.groq_api_key.get_secret_value().strip()
                if self._settings.groq_api_key
                else ""
            )
            if not key:
                raise ValidationAppError(
                    "GROQ_API_KEY must be configured before routing agents to Groq."
                )

        return provider

    def resolve_spec(
        self,
        role: LogicalRole,
        *,
        requested_provider: ProviderRequest = "default",
        has_private_docs: bool = False,
    ) -> ResolvedModelSpec:
        """Return resolved provider and CrewAI model identifier for a role."""
        provider = self.resolve_provider(
            role,
            requested_provider=requested_provider,
            has_private_docs=has_private_docs,
        )
        _, tier = _ROLE_GROUP_AND_TIER[role]

        if provider == "groq":
            raw_model = (
                self._settings.groq_default_model
                if tier == "default"
                else self._settings.groq_fast_model
            )
            model_name = raw_model.removeprefix("groq/")
            crewai_model = f"groq/{model_name}"
        else:
            raw_model = (
                self._settings.ollama_default_model
                if tier == "default"
                else self._settings.ollama_fast_model
            )
            model_name = raw_model.removeprefix("ollama/")
            crewai_model = f"ollama/{model_name}"

        return ResolvedModelSpec(
            role=role,
            provider=provider,
            model_name=model_name,
            crewai_model=crewai_model,
        )

    def build_llm(
        self,
        role: LogicalRole,
        *,
        requested_provider: ProviderRequest = "default",
        has_private_docs: bool = False,
        temperature: float = 0.2,
    ) -> Any:
        """Instantiate a configured CrewAI LLM bound to Ollama or Groq."""
        spec = self.resolve_spec(
            role,
            requested_provider=requested_provider,
            has_private_docs=has_private_docs,
        )
        logger.debug(
            "llm_routed",
            role=spec.role,
            provider=spec.provider,
            model=spec.crewai_model,
        )
        if spec.provider == "groq":
            assert self._settings.groq_api_key is not None
            return LLM(
                model=spec.crewai_model,
                api_key=self._settings.groq_api_key.get_secret_value(),
                temperature=temperature,
                timeout=60,
            )

        return LLM(
            model=spec.crewai_model,
            base_url=self._settings.ollama_base_url,
            temperature=temperature,
            timeout=120,
        )

    def effective_max_rpm(
        self,
        *,
        requested_provider: ProviderRequest = "default",
        has_private_docs: bool = False,
    ) -> int:
        """Return safe Crew max_rpm throttling based on active provider."""
        provider = self.resolve_provider(
            "planner",
            requested_provider=requested_provider,
            has_private_docs=has_private_docs,
        )
        return self._settings.groq_max_rpm if provider == "groq" else 20

    def _hybrid_provider_for_role(self, role: LogicalRole) -> ProviderName:
        group, _ = _ROLE_GROUP_AND_TIER[role]
        override_map: dict[str, ProviderName | None] = {
            "planner": self._settings.planner_llm_provider,
            "researcher": self._settings.researcher_llm_provider,
            "synthesizer": self._settings.synthesizer_llm_provider,
            "evaluator": self._settings.evaluator_llm_provider,
        }
        chosen = override_map.get(group)
        if chosen is not None:
            return chosen
        # Sensible hybrid default: keep local Ollama for doc/RAG roles, Groq for reasoning/eval.
        if role in ("doc_analysis", "rag_retrieval"):
            return "ollama"
        return "groq" if self._settings.groq_api_key else "ollama"
