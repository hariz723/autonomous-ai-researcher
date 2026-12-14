"""Session-scoped CrewAI Memory manager preventing cross-user leaks and unverified LTM writes."""

import shutil
import uuid
from pathlib import Path
from typing import Any

from crewai import Memory

from app.core.config import Settings
from app.core.exceptions import ValidationAppError


class SessionMemoryManager:
    """Provides isolated session-only CrewAI Memory scoped by {workspace_id}/{session_id}."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._base_dir = Path(settings.crewai_storage_dir).resolve()

    def session_storage_dir(
        self,
        *,
        workspace_id: uuid.UUID | str,
        session_id: uuid.UUID | str,
    ) -> Path:
        """Compute and validate an isolated directory path for a single research session."""
        try:
            ws_uuid = str(uuid.UUID(str(workspace_id)))
            sess_uuid = str(uuid.UUID(str(session_id)))
        except ValueError as exc:
            raise ValidationAppError("workspace_id and session_id must be valid UUIDs.") from exc

        target = (self._base_dir / ws_uuid / sess_uuid).resolve()
        if not target.is_relative_to(self._base_dir):
            raise ValidationAppError("Resolved CrewAI session storage path escaped base dir.")
        return target

    def session_root_scope(
        self,
        *,
        workspace_id: uuid.UUID | str,
        session_id: uuid.UUID | str,
    ) -> str:
        ws_uuid = str(uuid.UUID(str(workspace_id)))
        sess_uuid = str(uuid.UUID(str(session_id)))
        return f"/workspaces/{ws_uuid}/sessions/{sess_uuid}"

    def build_session_memory(
        self,
        *,
        workspace_id: uuid.UUID | str,
        session_id: uuid.UUID | str,
        use_ollama_embedder: bool = True,
    ) -> Memory:
        """Build an isolated CrewAI Memory instance for a single active research session."""
        storage_path = self.session_storage_dir(workspace_id=workspace_id, session_id=session_id)
        storage_path.mkdir(parents=True, exist_ok=True)
        root_scope = self.session_root_scope(workspace_id=workspace_id, session_id=session_id)

        embedder_cfg: dict[str, Any] | None = None
        if use_ollama_embedder:
            embedder_cfg = {
                "provider": "ollama",
                "config": {
                    "model_name": self._settings.ollama_embedding_model,
                    "url": f"{self._settings.ollama_base_url.rstrip('/')}/api/embeddings",
                },
            }

        return Memory(
            root_scope=root_scope,
            storage=str(storage_path),
            embedder=embedder_cfg,
            read_only=False,
        )

    def cleanup_session(
        self,
        *,
        workspace_id: uuid.UUID | str,
        session_id: uuid.UUID | str,
    ) -> bool:
        """Remove ephemeral CrewAI session working memory directory safely."""
        storage_path = self.session_storage_dir(workspace_id=workspace_id, session_id=session_id)
        if storage_path.exists():
            shutil.rmtree(storage_path)
            return True
        return False
