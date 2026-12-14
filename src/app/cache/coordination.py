"""Redis job queues, Lua-safe distributed locks, status snapshots, rate limits, and cache."""

import json
import uuid
from collections.abc import Awaitable
from typing import Any, cast

import redis.asyncio as aioredis

RESEARCH_QUEUE = "queue:research"
INGESTION_QUEUE = "queue:ingestion"
DEAD_LETTER_QUEUE = "queue:dlq"

_LUA_RENEW_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], tonumber(ARGV[2]))
end
return 0
"""

_LUA_RELEASE_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


class RedisCoordinator:
    """Coordinates ephemeral workflow state, queues, locks, and caches in Redis."""

    def __init__(
        self,
        client: aioredis.Redis,
        *,
        status_ttl_seconds: int = 86400,
        lock_ttl_seconds: int = 120,
    ) -> None:
        self._client = client
        self._status_ttl = status_ttl_seconds
        self._lock_ttl = lock_ttl_seconds

    async def enqueue_job(self, queue_name: str, payload: dict[str, Any]) -> None:
        await cast(Awaitable[int], self._client.lpush(queue_name, json.dumps(payload)))

    async def dequeue_job(
        self, queue_name: str, *, timeout_seconds: int = 2
    ) -> dict[str, Any] | None:
        item = await cast(
            Awaitable[tuple[str, str] | None],
            self._client.brpop([queue_name], timeout=timeout_seconds),
        )
        if item is None:
            return None
        _, raw_payload = item
        parsed = json.loads(raw_payload)
        return dict(parsed)

    async def move_to_dlq(self, payload: dict[str, Any], *, reason: str) -> None:
        dlq_entry = {"payload": payload, "reason": reason}
        await cast(Awaitable[int], self._client.lpush(DEAD_LETTER_QUEUE, json.dumps(dlq_entry)))

    def _lock_key(self, session_id: uuid.UUID | str) -> str:
        return f"lock:session:{session_id}"

    async def acquire_session_lock(
        self,
        session_id: uuid.UUID | str,
        owner_token: str,
        *,
        ttl_seconds: int | None = None,
    ) -> bool:
        ttl = ttl_seconds or self._lock_ttl
        acquired = await self._client.set(self._lock_key(session_id), owner_token, nx=True, ex=ttl)
        return bool(acquired)

    async def renew_session_lock(
        self,
        session_id: uuid.UUID | str,
        owner_token: str,
        *,
        ttl_seconds: int | None = None,
    ) -> bool:
        ttl = ttl_seconds or self._lock_ttl
        res = await cast(
            Awaitable[int],
            self._client.eval(
                _LUA_RENEW_LOCK, 1, self._lock_key(session_id), owner_token, str(ttl)
            ),
        )
        return int(res) == 1

    async def release_session_lock(
        self,
        session_id: uuid.UUID | str,
        owner_token: str,
    ) -> bool:
        res = await cast(
            Awaitable[int],
            self._client.eval(_LUA_RELEASE_LOCK, 1, self._lock_key(session_id), owner_token),
        )
        return int(res) == 1

    def _status_key(self, session_id: uuid.UUID | str) -> str:
        return f"status:session:{session_id}"

    async def set_status_snapshot(
        self,
        session_id: uuid.UUID | str,
        *,
        stage: str,
        active_agent: str | None = None,
        progress_pct: int = 0,
    ) -> None:
        key = self._status_key(session_id)
        mapping = {
            "stage": stage,
            "active_agent": active_agent or "",
            "progress_pct": str(progress_pct),
        }
        await cast(Awaitable[int], self._client.hset(key, mapping=mapping))
        await self._client.expire(key, self._status_ttl)

    async def get_status_snapshot(self, session_id: uuid.UUID | str) -> dict[str, str]:
        data = await cast(
            Awaitable[dict[str, str]],
            self._client.hgetall(self._status_key(session_id)),
        )
        return dict(data)

    async def check_rate_limit(self, key: str, *, limit: int, window_seconds: int) -> bool:
        """Increment a rate-limit counter and return True if request is within limit."""
        current = int(await self._client.incr(key))
        if current == 1:
            await self._client.expire(key, window_seconds)
        return current <= limit

    async def set_cached_json(
        self, key: str, value: Any, *, ttl_seconds: int = 900
    ) -> None:
        await self._client.set(key, json.dumps(value), ex=ttl_seconds)

    async def get_cached_json(self, key: str) -> Any | None:
        raw = await self._client.get(key)
        return json.loads(raw) if raw is not None else None
