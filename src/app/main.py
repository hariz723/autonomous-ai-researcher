"""FastAPI application factory, middleware, lifespan, and router registration."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from qdrant_client import AsyncQdrantClient

from app.api.v1 import api_v1_router
from app.cache.coordination import RedisCoordinator
from app.cache.redis_client import RedisManager
from app.core.config import Settings, get_settings, validate_deployment_secrets
from app.core.exceptions import _problem_response, register_exception_handlers
from app.core.logging import configure_logging
from app.core.security import decode_access_token
from app.core.telemetry import setup_telemetry
from app.db.session import DatabaseManager
from app.memory.qdrant_collections import QdrantCollectionManager

logger = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(
        log_level=resolved_settings.log_level,
        json_logs=resolved_settings.env != "development",
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        validate_deployment_secrets(resolved_settings)
        db_manager = DatabaseManager(resolved_settings)
        redis_manager = RedisManager(resolved_settings)
        qdrant_client = AsyncQdrantClient(
            url=resolved_settings.qdrant_url,
            check_compatibility=False,
        )
        app_instance.state.db = db_manager
        app_instance.state.redis = redis_manager
        app_instance.state.qdrant = qdrant_client
        if resolved_settings.ensure_qdrant_on_startup:
            await QdrantCollectionManager(
                qdrant_client,
                chunks_collection=resolved_settings.qdrant_chunks_collection,
                knowledge_collection=resolved_settings.qdrant_knowledge_collection,
            ).ensure_collections(resolved_settings.ollama_embedding_dim)
        telemetry = setup_telemetry(app_instance, resolved_settings)
        app_instance.state.telemetry = telemetry
        logger.info(
            "application_started",
            app_name=resolved_settings.app_name,
            env=resolved_settings.env,
        )
        try:
            yield
        finally:
            telemetry.shutdown()
            await qdrant_client.close()
            await redis_manager.close()
            await db_manager.dispose()
            logger.info("application_stopped", app_name=resolved_settings.app_name)

    docs_url = f"{resolved_settings.api_v1_prefix}/docs" if resolved_settings.expose_docs else None
    openapi_url = (
        f"{resolved_settings.api_v1_prefix}/openapi.json"
        if resolved_settings.expose_docs
        else None
    )

    app = FastAPI(
        title="Autonomous AI Research & Intelligence Platform",
        version=resolved_settings.app_version,
        docs_url=docs_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.runtime_thresholds = {}

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def rate_limit_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if (
            not resolved_settings.rate_limit_enabled
            or request.method == "OPTIONS"
            or request.url.path.startswith(f"{resolved_settings.api_v1_prefix}/health")
        ):
            return await call_next(request)

        redis_mgr = getattr(request.app.state, "redis", None)
        if redis_mgr is None:
            return await call_next(request)

        limit = resolved_settings.rate_limit_ip_requests_per_minute
        client_ip = request.client.host if request.client else "unknown"
        rl_key = f"rl:ip:{client_ip}"
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
            try:
                claims = decode_access_token(token, resolved_settings)
                rl_key = f"rl:user:{claims.sub}"
                limit = resolved_settings.rate_limit_requests_per_minute
            except Exception:
                pass

        try:
            coord = RedisCoordinator(
                redis_mgr.client,
                status_ttl_seconds=resolved_settings.redis_status_ttl_seconds,
                lock_ttl_seconds=resolved_settings.redis_lock_ttl_seconds,
            )
            allowed = await coord.check_rate_limit(rl_key, limit=limit, window_seconds=60)
        except Exception as exc:
            logger.warning("rate_limiter_unavailable", error=str(exc))
            return await call_next(request)

        if not allowed:
            resp = _problem_response(
                status_code=429,
                error_code="RATE_LIMITED",
                title="Rate Limit Exceeded",
                detail="Too many requests. Please retry after the rate-limit window.",
                correlation_id=getattr(request.state, "correlation_id", None),
            )
            resp.headers["Retry-After"] = "60"
            return resp

        return await call_next(request)

    @app.middleware("http")
    async def correlation_and_security_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        correlation_id = request.headers.get("X-Request-ID") or f"req_{uuid.uuid4().hex[:12]}"
        request.state.correlation_id = correlation_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(correlation_id=correlation_id)

        response = await call_next(request)
        response.headers["X-Request-ID"] = correlation_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    register_exception_handlers(app)
    app.include_router(api_v1_router, prefix=resolved_settings.api_v1_prefix)
    return app


app = create_app()
