"""Pub/Sub + PostgreSQL durable event bus for live research execution streaming."""

import json
import uuid
from typing import Any

import redis.asyncio as aioredis
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.research_repo import ResearchRepository


def run_events_channel(session_id: uuid.UUID | str) -> str:
    """Return canonical Redis Pub/Sub channel name for a research session."""
    return f"run:events:{session_id}"


class RunEventBus:
    """Publishes real-time events to Redis Pub/Sub and persists durable milestones."""

    def __init__(self, redis_client: aioredis.Redis) -> None:
        self._redis = redis_client

    async def emit(
        self,
        *,
        session_id: uuid.UUID,
        event_type: str,
        payload: dict[str, Any],
        db_session: AsyncSession | None = None,
    ) -> int | None:
        seq: int | None = None
        if db_session is not None:
            repo = ResearchRepository(db_session)
            row = await repo.append_run_event(
                session_id=session_id,
                event_type=event_type,
                payload_json=payload,
            )
            seq = row.seq

        envelope = {
            "seq": seq,
            "session_id": str(session_id),
            "event_type": event_type,
            "payload": payload,
        }
        await self._redis.publish(run_events_channel(session_id), json.dumps(envelope))
        return seq
