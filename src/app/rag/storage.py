"""Swappable document storage backend and upload validation helpers."""

import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import Protocol

from app.core.config import Settings
from app.core.exceptions import ForbiddenError, PayloadTooLargeError, ValidationAppError

ALLOWED_DOCUMENT_MIMES: dict[str, tuple[str, ...]] = {
    "application/pdf": (".pdf",),
    "text/plain": (".txt",),
    "text/markdown": (".md", ".markdown"),
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": (".docx",),
}

# Accepted by internal tools (keeps backwards compatibility for CSV text logs if used internally)
TOOL_ALLOWED_MIMES: dict[str, tuple[str, ...]] = {
    **ALLOWED_DOCUMENT_MIMES,
    "text/plain": (".txt", ".log", ".csv"),
}

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class StorageBackend(Protocol):
    """Abstract storage interface swappable between local volume and S3/MinIO."""

    def save_bytes(self, storage_key: str, data: bytes) -> None: ...

    def read_bytes(self, storage_key: str) -> bytes: ...

    def exists(self, storage_key: str) -> bool: ...

    def delete(self, storage_key: str) -> bool: ...


class LocalVolumeStorage:
    """Path-traversal-safe atomic local filesystem storage backend."""

    def __init__(self, root_dir: str | Path) -> None:
        self._root = Path(root_dir).resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root_dir(self) -> Path:
        return self._root

    def _resolve_key(self, storage_key: str) -> Path:
        clean_key = storage_key.strip().lstrip("/")
        if not clean_key or ".." in Path(clean_key).parts:
            raise ForbiddenError("Invalid storage key path.")
        target = (self._root / clean_key).resolve()
        if not target.is_relative_to(self._root):
            raise ForbiddenError("Storage path traversal blocked.")
        return target

    def save_bytes(self, storage_key: str, data: bytes) -> None:
        target = self._resolve_key(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_name(f".tmp_{uuid.uuid4().hex}_{target.name}")
        try:
            tmp_path.write_bytes(data)
            os.replace(tmp_path, target)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    def read_bytes(self, storage_key: str) -> bytes:
        target = self._resolve_key(storage_key)
        if not target.is_file():
            raise FileNotFoundError(f"Stored object not found: {storage_key}")
        return target.read_bytes()

    def exists(self, storage_key: str) -> bool:
        target = self._resolve_key(storage_key)
        return target.is_file()

    def delete(self, storage_key: str) -> bool:
        target = self._resolve_key(storage_key)
        if target.is_file():
            target.unlink()
            return True
        return False


def build_storage_backend(settings: Settings) -> StorageBackend:
    """Construct configured StorageBackend (LocalVolumeStorage in v1)."""
    return LocalVolumeStorage(settings.local_storage_dir)


def sanitize_upload_filename(filename: str) -> str:
    """Normalize an uploaded filename to a safe basename."""
    base = Path(filename or "document.txt").name
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    return cleaned or "document.txt"


def detect_mime_from_extension(
    filename: str,
    *,
    allowed_mimes: dict[str, tuple[str, ...]] | None = None,
) -> str | None:
    """Infer MIME type from filename extension against allowed map."""
    mapping = allowed_mimes or ALLOWED_DOCUMENT_MIMES
    lower = filename.lower()
    for mime, exts in mapping.items():
        if any(lower.endswith(ext) for ext in exts):
            return mime
    return None


def resolve_document_mime(
    *,
    filename: str,
    declared_mime: str | None = None,
    allowed_mimes: dict[str, tuple[str, ...]] | None = None,
) -> str:
    """Resolve and validate document MIME type from filename and optional content-type."""
    mapping = allowed_mimes or ALLOWED_DOCUMENT_MIMES
    ext_mime = detect_mime_from_extension(filename, allowed_mimes=mapping)
    normalized_declared = (declared_mime or "").split(";")[0].strip().lower()

    if ext_mime is not None:
        if normalized_declared and normalized_declared not in {
            ext_mime,
            "application/octet-stream",
            "text/plain",
        }:
            raise ValidationAppError(
                f"Content-Type '{normalized_declared}' does not match extension for '{filename}'."
            )
        return ext_mime

    if normalized_declared in mapping:
        return normalized_declared

    raise ValidationAppError(
        f"Unsupported document type for '{filename}'. Allowed formats: PDF, TXT, MD, DOCX."
    )


def validate_document_magic_bytes(raw_bytes: bytes, mime_type: str) -> None:
    """Validate file signature magic bytes / UTF-8 text integrity."""
    if mime_type == "application/pdf":
        if not raw_bytes.startswith(b"%PDF-"):
            raise ValidationAppError("Invalid PDF header signature (%PDF- missing).")
    elif mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        if not raw_bytes.startswith(b"PK\x03\x04"):
            raise ValidationAppError("Invalid DOCX container signature (PK header missing).")
    elif mime_type in {"text/plain", "text/markdown"}:
        if b"\x00" in raw_bytes[:8192]:
            raise ValidationAppError("Binary null bytes are not allowed in TXT/MD documents.")
    else:
        raise ValidationAppError(f"Unsupported MIME type '{mime_type}'.")


def validate_upload_size(raw_bytes: bytes, *, max_upload_size_mb: int) -> None:
    """Enforce non-empty upload size within configured MAX_UPLOAD_SIZE_MB."""
    if not raw_bytes:
        raise ValidationAppError("Uploaded file is empty.")
    max_bytes = max_upload_size_mb * 1024 * 1024
    if len(raw_bytes) > max_bytes:
        raise PayloadTooLargeError(
            f"Uploaded file ({len(raw_bytes)} bytes) exceeds {max_upload_size_mb} MB limit."
        )


def compute_sha256(raw_bytes: bytes) -> str:
    """Compute lowercase hexadecimal SHA-256 digest."""
    return hashlib.sha256(raw_bytes).hexdigest()


def build_storage_key(workspace_id: uuid.UUID, document_id: uuid.UUID, safe_filename: str) -> str:
    """Build deterministic workspace-scoped object storage key."""
    return f"{workspace_id}/{document_id}_{safe_filename}"
