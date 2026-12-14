"""Async Redis connection manager lifecycle."""

import redis.asyncio as aioredis

from app.core.config import Settings


class RedisManager:
    """Manages async Redis client lifecycle for queues, locks, cache, and Pub/Sub."""

    def __init__(self, settings: Settings) -> None:
        self.client: aioredis.Redis = aioredis.from_url(  # type: ignore[no-untyped-call]
            settings.redis_url,
            decode_responses=True,
        )

    async def ping(self) -> bool:
        return bool(await self.client.ping())

    async def close(self) -> None:
        await self.client.aclose()
