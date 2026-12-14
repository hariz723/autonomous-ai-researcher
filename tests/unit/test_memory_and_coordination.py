"""Unit tests for Qdrant vector scoping, composite scoring, and CrewAI session memory."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import Settings
from app.core.exceptions import ForbiddenError, ValidationAppError
from app.memory.crewai_memory import SessionMemoryManager
from app.memory.qdrant_collections import (
    KnowledgeVectorStore,
    compute_composite_knowledge_score,
)


def test_knowledge_vector_store_requires_valid_workspace_id() -> None:
    with pytest.raises(ForbiddenError):
        KnowledgeVectorStore._require_workspace_id(None)
    with pytest.raises(ForbiddenError):
        KnowledgeVectorStore._require_workspace_id("   ")
    with pytest.raises(ValidationAppError):
        KnowledgeVectorStore._require_workspace_id("not-a-uuid")

    valid = uuid.uuid4()
    assert KnowledgeVectorStore._require_workspace_id(valid) == str(valid)


def test_composite_knowledge_score_prefers_fresh_high_confidence() -> None:
    now = datetime.now(UTC)
    fresh = compute_composite_knowledge_score(
        similarity=0.85,
        confidence=0.95,
        verified_at_iso=now.isoformat(),
        now=now,
    )
    stale = compute_composite_knowledge_score(
        similarity=0.85,
        confidence=0.60,
        verified_at_iso=(now - timedelta(days=180)).isoformat(),
        now=now,
    )
    assert fresh > stale


def test_session_memory_manager_isolates_and_cleans_sessions(tmp_path: object) -> None:
    settings = Settings(env="test", crewai_storage_dir=str(tmp_path))
    manager = SessionMemoryManager(settings)

    ws1 = uuid.uuid4()
    ws2 = uuid.uuid4()
    s1 = uuid.uuid4()
    s2 = uuid.uuid4()

    with pytest.raises(ValidationAppError):
        manager.session_storage_dir(workspace_id="../escape", session_id=s1)

    mem1 = manager.build_session_memory(workspace_id=ws1, session_id=s1, use_ollama_embedder=False)
    mem2 = manager.build_session_memory(workspace_id=ws2, session_id=s2, use_ollama_embedder=False)

    assert mem1.root_scope == f"/workspaces/{ws1}/sessions/{s1}"
    assert mem2.root_scope == f"/workspaces/{ws2}/sessions/{s2}"
    dir1 = manager.session_storage_dir(workspace_id=ws1, session_id=s1)
    dir2 = manager.session_storage_dir(workspace_id=ws2, session_id=s2)
    assert dir1.exists() and dir2.exists() and dir1 != dir2

    assert manager.cleanup_session(workspace_id=ws1, session_id=s1) is True
    assert not dir1.exists()
    assert dir2.exists()
