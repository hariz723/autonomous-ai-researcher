"""FastAPI dependency injection providers for DB sessions, JWT auth, RBAC, and workspaces."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from qdrant_client import AsyncQdrantClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.coordination import RedisCoordinator
from app.cache.event_bus import RunEventBus
from app.cache.redis_client import RedisManager
from app.core.config import Settings
from app.core.exceptions import ForbiddenError, UnauthorizedError, ValidationAppError
from app.core.security import decode_access_token, hash_password
from app.db.models.user import User, Workspace
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.workspace_repo import WorkspaceRepository
from app.db.session import DatabaseManager
from app.memory.qdrant_collections import DocumentChunkVectorStore, KnowledgeVectorStore
from app.rag.rag_service import RAGService
from app.rag.storage import StorageBackend, build_storage_backend
from app.services.auth_service import AuthService
from app.services.document_service import DocumentService
from app.services.hitl_service import HITLService
from app.services.knowledge_service import KnowledgeService, OllamaEmbeddingClient
from app.services.report_export_service import ReportExportService
from app.services.research_service import ResearchService
from app.services.settings_service import SettingsService

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class WorkspaceContext:
    """Authenticated user + verified workspace tenant boundary."""

    user: User
    workspace: Workspace
    workspace_role: str


def get_app_settings(request: Request) -> Settings:
    """Return Settings attached to app.state."""
    settings: Settings = request.app.state.settings
    return settings


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield a transactional AsyncSession from app.state.db."""
    db: DatabaseManager = request.app.state.db
    async for session in db.session():
        yield session


def get_auth_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AuthService:
    """Provide an AuthService bound to the current request's DB session and settings."""
    return AuthService(session=session, settings=settings)


def get_redis_coordinator(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> RedisCoordinator:
    """Return a RedisCoordinator backed by the app's async Redis pool."""
    redis_manager: RedisManager = request.app.state.redis
    return RedisCoordinator(
        redis_manager.client,
        status_ttl_seconds=settings.redis_status_ttl_seconds,
        lock_ttl_seconds=settings.redis_lock_ttl_seconds,
    )


def get_event_bus(request: Request) -> RunEventBus:
    """Return RunEventBus publishing to Redis Pub/Sub."""
    redis_manager: RedisManager = request.app.state.redis
    return RunEventBus(redis_manager.client)


def get_knowledge_vector_store(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> KnowledgeVectorStore:
    """Return workspace-scoped Qdrant KnowledgeVectorStore."""
    qdrant_client: AsyncQdrantClient = request.app.state.qdrant
    return KnowledgeVectorStore(
        qdrant_client,
        collection_name=settings.qdrant_knowledge_collection,
    )


def get_document_chunk_store(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DocumentChunkVectorStore:
    """Return workspace-scoped Qdrant DocumentChunkVectorStore."""
    qdrant_client: AsyncQdrantClient = request.app.state.qdrant
    return DocumentChunkVectorStore(
        qdrant_client,
        collection_name=settings.qdrant_chunks_collection,
    )


def get_storage_backend(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> StorageBackend:
    """Return configured StorageBackend."""
    return build_storage_backend(settings)


def get_document_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    storage: Annotated[StorageBackend, Depends(get_storage_backend)],
    chunk_store: Annotated[DocumentChunkVectorStore, Depends(get_document_chunk_store)],
    redis_coordinator: Annotated[RedisCoordinator, Depends(get_redis_coordinator)],
) -> DocumentService:
    """Provide DocumentService bound to request DB session, storage, Qdrant, and Redis."""
    return DocumentService(
        db_session=session,
        settings=settings,
        storage=storage,
        chunk_store=chunk_store,
        redis_coordinator=redis_coordinator,
    )


def get_rag_service(
    settings: Annotated[Settings, Depends(get_app_settings)],
    chunk_store: Annotated[DocumentChunkVectorStore, Depends(get_document_chunk_store)],
    knowledge_store: Annotated[KnowledgeVectorStore, Depends(get_knowledge_vector_store)],
) -> RAGService:
    """Provide Layer 06 RAGService backed by Qdrant hybrid search and Ollama embeddings."""
    return RAGService(
        settings=settings,
        chunk_store=chunk_store,
        embedder=OllamaEmbeddingClient(settings),
        knowledge_store=knowledge_store,
    )


def get_knowledge_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    knowledge_store: Annotated[KnowledgeVectorStore, Depends(get_knowledge_vector_store)],
) -> KnowledgeService:
    """Provide KnowledgeService synchronized with PostgreSQL and Qdrant."""
    return KnowledgeService(
        db_session=session,
        vector_store=knowledge_store,
        embedder=OllamaEmbeddingClient(settings),
    )


def get_hitl_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    redis_coordinator: Annotated[RedisCoordinator, Depends(get_redis_coordinator)],
    event_bus: Annotated[RunEventBus, Depends(get_event_bus)],
    knowledge_service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> HITLService:
    """Provide HITLService for optimistic-locked plan/report approvals and rejections."""
    return HITLService(
        db_session=session,
        settings=settings,
        redis_coordinator=redis_coordinator,
        event_bus=event_bus,
        knowledge_service=knowledge_service,
    )


def get_research_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    redis_coordinator: Annotated[RedisCoordinator, Depends(get_redis_coordinator)],
    event_bus: Annotated[RunEventBus, Depends(get_event_bus)],
) -> ResearchService:
    """Provide ResearchService for run lifecycle, timeline, and SSE streaming."""
    redis_manager: RedisManager = request.app.state.redis
    return ResearchService(
        db_session=session,
        settings=settings,
        redis_coordinator=redis_coordinator,
        redis_client=redis_manager.client,
        event_bus=event_bus,
    )


def get_report_export_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ReportExportService:
    """Provide ReportExportService for retrieving and rendering Markdown/JSON/PDF/DOCX."""
    return ReportExportService(db_session=session, settings=settings)


def get_settings_service(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> SettingsService:
    """Provide SettingsService for non-secret runtime views and admin threshold overrides."""
    redis_mgr: RedisManager | None = getattr(request.app.state, "redis", None)
    coord = (
        RedisCoordinator(
            redis_mgr.client,
            status_ttl_seconds=settings.redis_status_ttl_seconds,
            lock_ttl_seconds=settings.redis_lock_ttl_seconds,
        )
        if redis_mgr is not None
        else None
    )
    overrides = getattr(request.app.state, "runtime_thresholds", None)
    if overrides is None:
        overrides = {}
        request.app.state.runtime_thresholds = overrides
    return SettingsService(
        settings=settings,
        redis_coordinator=coord,
        app_overrides=overrides,
    )


async def _get_or_bootstrap_local_user(session: AsyncSession) -> User:
    repo = UserRepository(session)
    email = "local-dev@research-platform.local"
    user = await repo.get_by_email(email)
    if user is None:
        user = await repo.create(
            email=email,
            full_name="Local Developer",
            password_hash=hash_password("local-dev-only-unusable-password"),
            role="admin",
        )
        ws_repo = WorkspaceRepository(session)
        await ws_repo.create_workspace_with_owner(
            name="Local Workspace",
            slug=f"ws-{user.id.hex[:12]}",
            owner_id=user.id,
        )
    return user


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> User:
    """Authenticate caller via JWT Bearer token (or local_single_user in non-prod)."""
    if credentials is None or not credentials.credentials:
        if settings.auth_mode == "local_single_user" and settings.env != "production":
            return await _get_or_bootstrap_local_user(session)
        raise UnauthorizedError("Missing bearer authentication token.")

    payload = decode_access_token(credentials.credentials, settings)
    user = await UserRepository(session).get_by_id(payload.sub)
    if user is None:
        raise UnauthorizedError("Authenticated user no longer exists.")
    if not user.is_active:
        raise ForbiddenError("User account is inactive.")
    return user


def require_roles(*allowed_roles: str) -> Callable[..., Awaitable[User]]:
    """Build a FastAPI dependency enforcing global RBAC role membership."""

    async def _role_checker(
        current_user: Annotated[User, Depends(get_current_user)],
    ) -> User:
        if current_user.role not in allowed_roles:
            raise ForbiddenError(
                f"Role '{current_user.role}' lacks permission for this operation."
            )
        return current_user

    return _role_checker


async def get_workspace_context(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    x_workspace_id: Annotated[str | None, Header(alias="X-Workspace-Id")] = None,
) -> WorkspaceContext:
    """Resolve and verify the caller's active workspace membership (prevents IDOR)."""
    ws_repo = WorkspaceRepository(session)
    memberships = await ws_repo.list_user_workspaces(current_user.id)
    if not memberships:
        raise ForbiddenError("User does not belong to any workspace.")

    if x_workspace_id is None:
        workspace, member = memberships[0]
        return WorkspaceContext(
            user=current_user,
            workspace=workspace,
            workspace_role=member.workspace_role,
        )

    try:
        requested_ws_id = uuid.UUID(x_workspace_id)
    except ValueError as exc:
        raise ValidationAppError("X-Workspace-Id header must be a valid UUID.") from exc

    for workspace, member in memberships:
        if workspace.id == requested_ws_id:
            return WorkspaceContext(
                user=current_user,
                workspace=workspace,
                workspace_role=member.workspace_role,
            )

    raise ForbiddenError("Access to requested workspace is denied.")
