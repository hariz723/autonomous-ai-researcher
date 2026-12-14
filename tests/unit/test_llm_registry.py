"""Unit tests for dual Ollama/Groq LLM routing, privacy guardrails, and safe tools."""

import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.exceptions import ForbiddenError, ValidationAppError
from app.orchestration.llm_registry import LLMModelRegistry
from app.orchestration.tool_interfaces import SafeCalculatorTool


def test_settings_requires_groq_api_key_when_groq_enabled() -> None:
    with pytest.raises(ValidationError, match="GROQ_API_KEY"):
        Settings(env="test", llm_provider="groq", groq_api_key=None)

    with pytest.raises(ValidationError, match="GROQ_API_KEY"):
        Settings(env="test", llm_provider="groq", groq_api_key=SecretStr("   "))


def test_registry_ollama_routing_and_build() -> None:
    settings = Settings(env="test", llm_provider="ollama")
    registry = LLMModelRegistry(settings)

    planner_spec = registry.resolve_spec("planner")
    fast_spec = registry.resolve_spec("web_search")
    assert planner_spec.provider == "ollama"
    assert planner_spec.crewai_model == "ollama/qwen3.5:latest"
    assert fast_spec.crewai_model == "ollama/qwen3.5:4b"

    llm = registry.build_llm("planner")
    assert "qwen3.5:latest" in str(llm.model)


def test_registry_groq_and_hybrid_routing() -> None:
    groq_settings = Settings(
        env="test",
        llm_provider="groq",
        groq_api_key=SecretStr("gsk_test_dummy_secret_value"),
        groq_max_rpm=45,
    )
    groq_reg = LLMModelRegistry(groq_settings)
    assert groq_reg.resolve_spec("planner").crewai_model == "groq/llama-3.3-70b-versatile"
    assert groq_reg.resolve_spec("web_search").crewai_model == "groq/llama-3.1-8b-instant"
    assert groq_reg.effective_max_rpm() == 45

    groq_llm = groq_reg.build_llm("reviewer")
    assert str(groq_llm.model) == "groq/llama-3.3-70b-versatile"

    hybrid_settings = Settings(
        env="test",
        llm_provider="hybrid",
        groq_api_key=SecretStr("gsk_test_dummy_secret_value"),
    )
    hybrid_reg = LLMModelRegistry(hybrid_settings)
    assert hybrid_reg.resolve_spec("doc_analysis").provider == "ollama"
    assert hybrid_reg.resolve_spec("rag_retrieval").provider == "ollama"
    assert hybrid_reg.resolve_spec("planner").provider == "groq"
    assert hybrid_reg.resolve_spec("reviewer").provider == "groq"


def test_registry_blocks_groq_when_private_docs_attached_unless_allowed() -> None:
    settings = Settings(
        env="test",
        llm_provider="ollama",
        groq_api_key=SecretStr("gsk_test_dummy_secret_value"),
        allow_cloud_llm_with_private_docs=False,
    )
    registry = LLMModelRegistry(settings)

    with pytest.raises(ForbiddenError, match="private documents"):
        registry.resolve_spec("planner", requested_provider="groq", has_private_docs=True)

    # Ollama remains allowed with private documents
    assert (
        registry.resolve_spec("planner", requested_provider="ollama", has_private_docs=True)
        .provider
        == "ollama"
    )

    # Hybrid without key raises ValidationAppError if groq explicitly requested
    no_key_reg = LLMModelRegistry(Settings(env="test", llm_provider="ollama"))
    with pytest.raises(ValidationAppError, match="GROQ_API_KEY"):
        no_key_reg.resolve_spec("planner", requested_provider="groq", has_private_docs=False)


def test_safe_calculator_evaluates_math_and_blocks_code_execution() -> None:
    calc = SafeCalculatorTool()
    ok_res = calc._run("(120 - 80) / 80 * 100")
    assert '"ok": true' in ok_res
    assert "50.0" in ok_res

    blocked_res = calc._run("__import__('os').system('echo pwned')")
    assert '"ok": false' in blocked_res
