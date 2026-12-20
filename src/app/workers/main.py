"""Unified container worker runner, orphaned-session recovery, and heartbeat supervisor."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import signal
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

import redis.asyncio as aioredis
import structlog
from qdrant_client import AsyncQdrantClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cache.coordination import (
    DEAD_LETTER_QUEUE,
    RESEARCH_QUEUE,
    RedisCoordinator,
)
from app.cache.event_bus import RunEventBus
from app.cache.redis_client import RedisManager
from app.core.config import Settings, get_settings, validate_deployment_secrets
from app.core.logging import configure_logging
from app.db.models.research import ResearchSession
from app.db.repositories.research_repo import ResearchRepository
from app.db.session import DatabaseManager
from app.memory.qdrant_collections import (
    DocumentChunkVectorStore,
    KnowledgeVectorStore,
    QdrantCollectionManager,
)
from app.rag.ingestion_worker import IngestionWorker
from app.rag.storage import build_storage_backend
from app.services.hitl_service import HITLWatchdog
from app.services.knowledge_service import OllamaEmbeddingClient
from app.workers.research_worker import ResearchWorker

logger = structlog.get_logger(__name__)

SessionFactory = async_sessionmaker[AsyncSession] | Callable[[], Any]
WORKER_HEARTBEAT_KEY = "worker:heartbeat"
ORPHANED_ACTIVE_STATUSES: tuple[str, ...] = (
    "planning",
    "researching",
    "analyzing",
    "synthesizing",
    "evaluating",
    "self_correcting",
    "finalizing",
)


@dataclass(frozen=True)
class OrphanRecoveryReport:
    """Summary of startup orphaned-session reconciliation."""

    scanned: int
    requeued: int
    failed: int
    skipped_locked: int


async def reconcile_orphaned_sessions(
    session_factory: SessionFactory,
    redis_client: aioredis.Redis,
    *,
    redis_coordinator: RedisCoordinator | None = None,
    max_recovery_attempts: int = 3,
) -> OrphanRecoveryReport:
    """Recover or fail unlocked active sessions left behind by a crashed worker."""
    coord = redis_coordinator or RedisCoordinator(redis_client)
    requeued = 0
    failed = 0
    skipped_locked = 0

    async with session_factory() as db:
        stmt = select(ResearchSession).where(ResearchSession.status.in_(ORPHANED_ACTIVE_STATUSES))
        rows = list((await db.execute(stmt)).scalars().all())
        res_repo = ResearchRepository(db)

        for sess in rows:
            lock_exists = bool(await redis_client.exists(f"lock:session:{sess.id}"))
            if lock_exists:
                skipped_locked += 1
                continue

            if sess.attempt_number < max_recovery_attempts:
                sess.attempt_number += 1
                sess.status = "queued"
                sess.current_stage = "queued_recovery"
                await res_repo.append_run_event(
                    session_id=sess.id,
                    event_type="session_recovered",
                    payload_json={
                        "attempt_number": sess.attempt_number,
                        "reason": "unlocked_orphan_on_startup",
                    },
                )
                await coord.enqueue_job(
                    RESEARCH_QUEUE,
                    {
                        "session_id": str(sess.id),
                        "workspace_id": str(sess.workspace_id),
                        "recovered": True,
                    },
                )
                requeued += 1
            else:
                await res_repo.update_session_progress(
                    sess.id,
                    workspace_id=sess.workspace_id,
                    status="failed",
                    current_stage="failed",
                    error_summary="Session orphaned repeatedly across worker restarts.",
                    completed_at=datetime.now(UTC),
                )
                await res_repo.update_request_status(
                    sess.request_id,
                    workspace_id=sess.workspace_id,
                    status="failed",
                )
                await res_repo.append_run_event(
                    session_id=sess.id,
                    event_type="run_failed",
                    payload_json={"reason": "orphan_recovery_budget_exhausted"},
                )
                failed += 1

        if requeued or failed:
            await db.commit()

    report = OrphanRecoveryReport(
        scanned=requeued + failed + skipped_locked,
        requeued=requeued,
        failed=failed,
        skipped_locked=skipped_locked,
    )
    logger.info(
        "orphaned_session_reconciliation_complete",
        scanned=report.scanned,
        requeued=report.requeued,
        failed=report.failed,
        skipped_locked=report.skipped_locked,
    )
    return report


async def emit_worker_heartbeat(
    redis_client: aioredis.Redis,
    *,
    ttl_seconds: int = 45,
) -> int:
    """Record live worker heartbeat in Redis and emit warning when DLQ is non-empty."""
    now_iso = datetime.now(UTC).isoformat()
    await redis_client.set(WORKER_HEARTBEAT_KEY, now_iso, ex=ttl_seconds)
    dlq_length = int(await cast(Any, redis_client.llen(DEAD_LETTER_QUEUE)))
    if dlq_length > 0:
        logger.warning("dead_letter_queue_nonempty", dlq_length=dlq_length)
    return dlq_length


async def check_worker_health(settings: Settings | None = None) -> bool:
    """Return True when the worker heartbeat key is present in Redis."""
    resolved = settings or get_settings()
    client = aioredis.from_url(resolved.redis_url)  # type: ignore[no-untyped-call]
    try:
        heartbeat = await client.get(WORKER_HEARTBEAT_KEY)
        return heartbeat is not None
    except Exception as exc:
        logger.warning("worker_healthcheck_failed", error=str(exc))
        return False
    finally:
        await client.aclose()


async def run_worker_supervisor(stop_event: asyncio.Event | None = None) -> None:
    """Supervise ingestion worker, research worker, HITL watchdog, and heartbeats."""
    settings = get_settings()
    validate_deployment_secrets(settings)
    configure_logging(
        log_level=settings.log_level,
        json_logs=settings.env != "development",
    )
    db_mgr = DatabaseManager(settings)
    redis_mgr = RedisManager(settings)
    qdrant = AsyncQdrantClient(url=settings.qdrant_url, check_compatibility=False)
    shutdown_event = stop_event or asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, shutdown_event.set)

    try:
        embedder = OllamaEmbeddingClient(settings)
        if settings.verify_embedding_dim_on_startup:
            await embedder.verify_dimensions()
        if settings.ensure_qdrant_on_startup:
            await QdrantCollectionManager(
                qdrant,
                chunks_collection=settings.qdrant_chunks_collection,
                knowledge_collection=settings.qdrant_knowledge_collection,
            ).ensure_collections(settings.ollama_embedding_dim)

        coord = RedisCoordinator(
            redis_mgr.client,
            status_ttl_seconds=settings.redis_status_ttl_seconds,
            lock_ttl_seconds=settings.redis_lock_ttl_seconds,
        )
        event_bus = RunEventBus(redis_mgr.client)

        await reconcile_orphaned_sessions(
            db_mgr.session_factory,
            redis_mgr.client,
            redis_coordinator=coord,
        )

        ingestion_worker = IngestionWorker(
            session_factory=db_mgr.session_factory,
            settings=settings,
            storage=build_storage_backend(settings),
            chunk_store=DocumentChunkVectorStore(
                qdrant, collection_name=settings.qdrant_chunks_collection
            ),
            embedder=embedder,
            redis_coordinator=coord,
        )
        research_worker = ResearchWorker(
            session_factory=db_mgr.session_factory,
            settings=settings,
            redis_coordinator=coord,
            event_bus=event_bus,
            knowledge_store=KnowledgeVectorStore(
                qdrant, collection_name=settings.qdrant_knowledge_collection
            ),
            embedder=embedder,
        )

        async def _research_loop() -> None:
            while not shutdown_event.is_set():
                try:
                    await research_worker.run_once(timeout_seconds=2)
                except Exception as exc:
                    logger.exception("research_worker_loop_error", error=str(exc))
                    await asyncio.sleep(1.0)

        async def _watchdog_loop() -> None:
            while not shutdown_event.is_set():
                try:
                    async with db_mgr.session_factory() as db:
                        watchdog = HITLWatchdog(
                            db_session=db,
                            settings=settings,
                            event_bus=event_bus,
                        )
                        await watchdog.sweep_timeouts()
                except Exception as exc:
                    logger.warning("hitl_watchdog_loop_error", error=str(exc))
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(shutdown_event.wait(), timeout=60.0)

        async def _heartbeat_loop() -> None:
            while not shutdown_event.is_set():
                try:
                    await emit_worker_heartbeat(redis_mgr.client, ttl_seconds=45)
                except Exception as exc:
                    logger.warning("worker_heartbeat_error", error=str(exc))
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(shutdown_event.wait(), timeout=15.0)

        logger.info("worker_supervisor_started", env=settings.env)
        await asyncio.gather(
            ingestion_worker.run_forever(stop_event=shutdown_event),
            _research_loop(),
            _watchdog_loop(),
            _heartbeat_loop(),
        )
    finally:
        await qdrant.close()
        await redis_mgr.close()
        await db_mgr.dispose()
        logger.info("worker_supervisor_stopped")


def main() -> None:
    """CLI entrypoint for unified worker execution and Docker healthcheck."""
    parser = argparse.ArgumentParser(description="Unified background worker runner.")
    parser.add_argument(
        "--healthcheck",
        action="store_true",
        help="Check worker Redis heartbeat and exit 0 when healthy.",
    )
    args = parser.parse_args()
    if args.healthcheck:
        healthy = asyncio.run(check_worker_health())
        sys.exit(0 if healthy else 1)
    asyncio.run(run_worker_supervisor())


if __name__ == "__main__":
    main()
