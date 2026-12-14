"""CrewAI FlowPersistence implementations (in-memory and PostgreSQL checkpoints)."""

import asyncio
import uuid
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Protocol, TypeVar

from crewai.flow.persistence import FlowPersistence
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.models.research import FlowCheckpoint

T = TypeVar("T")


class CheckpointBackend(Protocol):
    """Backend protocol for storing and loading serialized CrewAI Flow state."""

    def init_backend(self) -> None: ...

    def save(self, flow_uuid: str, method_name: str, payload: dict[str, Any]) -> None: ...

    def load(self, flow_uuid: str) -> dict[str, Any] | None: ...


class InMemoryCheckpointBackend:
    """Thread-safe in-memory checkpoint backend ideal for deterministic unit tests."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, dict[str, Any]]] = {}

    def init_backend(self) -> None:
        return None

    def save(self, flow_uuid: str, method_name: str, payload: dict[str, Any]) -> None:
        self._store[flow_uuid] = (method_name, dict(payload))

    def load(self, flow_uuid: str) -> dict[str, Any] | None:
        entry = self._store.get(flow_uuid)
        return dict(entry[1]) if entry is not None else None


class AsyncPGCheckpointBackend:
    """PostgreSQL flow_checkpoints backend bridged safely from synchronous CrewAI hooks."""

    def __init__(self, database_url: str, schema_version: int = 1) -> None:
        self._database_url = database_url
        self._schema_version = schema_version

    def init_backend(self) -> None:
        return None

    def save(self, flow_uuid: str, method_name: str, payload: dict[str, Any]) -> None:
        self._run_sync(self._async_save(uuid.UUID(flow_uuid), method_name, payload))

    def load(self, flow_uuid: str) -> dict[str, Any] | None:
        return self._run_sync(self._async_load(uuid.UUID(flow_uuid)))

    async def _async_save(
        self, session_id: uuid.UUID, method_name: str, payload: dict[str, Any]
    ) -> None:
        engine = create_async_engine(self._database_url, poolclass=NullPool)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with factory() as session:
                existing = (
                    await session.execute(
                        select(FlowCheckpoint).where(FlowCheckpoint.session_id == session_id)
                    )
                ).scalar_one_or_none()
                if existing is None:
                    session.add(
                        FlowCheckpoint(
                            session_id=session_id,
                            method_name=method_name,
                            schema_version=self._schema_version,
                            state_payload=payload,
                        )
                    )
                else:
                    existing.method_name = method_name
                    existing.schema_version = self._schema_version
                    existing.state_payload = payload
                await session.commit()
        finally:
            await engine.dispose()

    async def _async_load(self, session_id: uuid.UUID) -> dict[str, Any] | None:
        engine = create_async_engine(self._database_url, poolclass=NullPool)
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        try:
            async with factory() as session:
                row = (
                    await session.execute(
                        select(FlowCheckpoint).where(FlowCheckpoint.session_id == session_id)
                    )
                ).scalar_one_or_none()
                return dict(row.state_payload) if row is not None else None
        finally:
            await engine.dispose()

    @staticmethod
    def _run_sync(coro: Coroutine[Any, Any, T]) -> T:
        """Execute async DB checkpoint I/O cleanly whether or not an event loop is running."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)

        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result()


class PostgresFlowPersistence(FlowPersistence):
    """CrewAI FlowPersistence adapter delegating to CheckpointBackend."""

    def __init__(self, backend: CheckpointBackend | None = None) -> None:
        self._backend: CheckpointBackend = backend or InMemoryCheckpointBackend()

    def init_db(self) -> None:
        self._backend.init_backend()

    def save_state(
        self,
        flow_uuid: str,
        method_name: str,
        state_data: dict[str, Any] | BaseModel,
    ) -> None:
        payload = (
            state_data.model_dump(mode="json")
            if isinstance(state_data, BaseModel)
            else dict(state_data)
        )
        self._backend.save(flow_uuid, method_name, payload)

    def load_state(self, flow_uuid: str) -> dict[str, Any] | None:
        return self._backend.load(flow_uuid)
