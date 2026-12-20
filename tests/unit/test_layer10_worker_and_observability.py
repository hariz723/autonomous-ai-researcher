"""Layer 10 unified worker recovery, heartbeat/DLQ monitoring, and OTel tests."""

import uuid
from contextlib import asynccontextmanager
from typing import Any

import pytest

from app.cache.coordination import DEAD_LETTER_QUEUE, RESEARCH_QUEUE
from app.core.config import Settings
from app.core.telemetry import setup_telemetry
from app.db.models.research import ResearchSession
from app.main import create_app
from app.workers.main import (
    WORKER_HEARTBEAT_KEY,
    emit_worker_heartbeat,
    reconcile_orphaned_sessions,
)


class _DummyScalarResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _DummyExecuteResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _DummyScalarResult:
        return _DummyScalarResult(self._rows)


class _FakeDBSession:
    def __init__(self, sessions: list[ResearchSession]) -> None:
        self._sessions = sessions
        self.committed = False
        self.events: list[tuple[uuid.UUID, str, dict[str, Any]]] = []
        self.failed_updates: list[uuid.UUID] = []

    async def execute(self, _stmt: Any) -> _DummyExecuteResult:
        return _DummyExecuteResult(self._sessions)

    async def commit(self) -> None:
        self.committed = True


class _FakeRedis:
    def __init__(self, *, locks: set[str] | None = None, dlq_items: int = 0) -> None:
        self.locks = locks or set()
        self.kv: dict[str, tuple[str, int | None]] = {}
        self.lists: dict[str, list[str]] = {
            DEAD_LETTER_QUEUE: ["x"] * dlq_items,
            RESEARCH_QUEUE: [],
        }

    async def exists(self, key: str) -> int:
        return 1 if key in self.locks else 0

    async def set(self, key: str, value: str, *, ex: int | None = None) -> bool:
        self.kv[key] = (value, ex)
        return True

    async def get(self, key: str) -> str | None:
        item = self.kv.get(key)
        return item[0] if item else None

    async def llen(self, key: str) -> int:
        return len(self.lists.get(key, []))

    async def lpush(self, key: str, value: str) -> int:
        self.lists.setdefault(key, []).insert(0, value)
        return len(self.lists[key])


@pytest.mark.asyncio
async def test_reconcile_orphaned_sessions_skips_locked_requeues_and_fails_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Startup orphan reconciliation handles locked, recoverable, and exhausted sessions."""
    ws_id = uuid.uuid4()
    locked_id = uuid.uuid4()
    recoverable_id = uuid.uuid4()
    exhausted_id = uuid.uuid4()

    s_locked = ResearchSession(
        id=locked_id,
        request_id=uuid.uuid4(),
        workspace_id=ws_id,
        attempt_number=1,
        status="researching",
        current_stage="researching",
    )
    s_recoverable = ResearchSession(
        id=recoverable_id,
        request_id=uuid.uuid4(),
        workspace_id=ws_id,
        attempt_number=1,
        status="synthesizing",
        current_stage="synthesizing",
    )
    s_exhausted = ResearchSession(
        id=exhausted_id,
        request_id=uuid.uuid4(),
        workspace_id=ws_id,
        attempt_number=3,
        status="evaluating",
        current_stage="evaluating",
    )

    fake_db = _FakeDBSession([s_locked, s_recoverable, s_exhausted])

    @asynccontextmanager
    async def _factory() -> Any:
        yield fake_db

    async def _append_event(
        _self: Any,
        *,
        session_id: uuid.UUID,
        event_type: str,
        payload_json: dict[str, Any],
    ) -> None:
        fake_db.events.append((session_id, event_type, payload_json))

    async def _update_prog(
        _self: Any,
        session_id: uuid.UUID,
        **kwargs: Any,
    ) -> None:
        fake_db.failed_updates.append(session_id)
        if session_id == exhausted_id:
            s_exhausted.status = str(kwargs["status"])

    async def _update_req(_self: Any, _req_id: uuid.UUID, **_kwargs: Any) -> None:
        return None

    from app.db.repositories.research_repo import ResearchRepository

    monkeypatch.setattr(ResearchRepository, "append_run_event", _append_event)
    monkeypatch.setattr(ResearchRepository, "update_session_progress", _update_prog)
    monkeypatch.setattr(ResearchRepository, "update_request_status", _update_req)

    fake_redis = _FakeRedis(locks={f"lock:session:{locked_id}"})
    report = await reconcile_orphaned_sessions(
        _factory, fake_redis, max_recovery_attempts=3  # type: ignore[arg-type]
    )

    assert report.scanned == 3
    assert report.skipped_locked == 1
    assert report.requeued == 1
    assert report.failed == 1
    assert fake_db.committed is True
    assert s_recoverable.status == "queued"
    assert s_recoverable.attempt_number == 2
    assert s_exhausted.status == "failed"
    assert len(fake_redis.lists[RESEARCH_QUEUE]) == 1
    assert len(fake_db.events) == 2


@pytest.mark.asyncio
async def test_emit_worker_heartbeat_and_telemetry_lifecycle() -> None:
    """Heartbeat writes TTL key, reports DLQ depth, and OTel shuts down cleanly."""
    fake_redis = _FakeRedis(dlq_items=2)
    dlq_depth = await emit_worker_heartbeat(fake_redis, ttl_seconds=45)  # type: ignore[arg-type]

    assert dlq_depth == 2
    assert WORKER_HEARTBEAT_KEY in fake_redis.kv
    assert fake_redis.kv[WORKER_HEARTBEAT_KEY][1] == 45

    settings = Settings(
        env="test",
        otel_enabled=True,
        otel_exporter_otlp_endpoint="http://127.0.0.1:4318/v1/traces",
        langfuse_enabled=False,
        ensure_qdrant_on_startup=False,
    )
    app = create_app(settings)
    handle = setup_telemetry(app, settings)
    assert handle.tracer_provider is not None
    assert handle.fastapi_instrumented is True
    assert handle.otlp_exporter_configured is True
    handle.shutdown()
