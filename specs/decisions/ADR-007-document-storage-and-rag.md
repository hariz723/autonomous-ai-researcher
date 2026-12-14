# ADR-007: Document Storage Abstraction & RAG Ingestion Pipeline

- **Status:** Proposed (Layer 02 Review)
- **Date:** 2026-12-14
- **Relates to:** `FR-05`–`FR-08`, `NFR-05`, `OQ-04`

## Context
Users upload heterogeneous documents (PDF, Markdown, TXT, DOCX, CSV) that must be stored securely, deduplicated, parsed into clean text chunks, embedded via Ollama, and indexed into Qdrant without blocking API requests.

## Decision
1. **Swappable Object Storage Abstraction (`StorageBackend`)**:
   - Store raw binary files outside PostgreSQL using a `StorageBackend` protocol:
     - Default v1 implementation: `LocalVolumeStorage` backed by a dedicated Docker volume (`/data/uploads`), writing files by UUID/SHA-256 key (never using raw user filenames on disk to prevent path traversal).
     - Future/production implementation: `S3StorageBackend` (compatible with MinIO/AWS S3) via configuration swap.
2. **Async Ingestion Pipeline**:
   - FastAPI validates extension, MIME magic bytes, and size limit (`MAX_UPLOAD_SIZE_MB`), computes SHA-256 checksum, persists `documents` record (`status = uploaded`), and enqueues ingestion to Redis.
   - Worker runs format-specific extractors (`pypdf`/`pymupdf` for PDF, `python-docx` for DOCX, UTF-8 reader for MD/TXT/CSV), checks non-empty extracted text, splits via token/character-aware recursive chunker with overlap, calls Ollama embedding model in batches, and upserts points to Qdrant `document_chunks`.
   - Document scope supports both **workspace library** (reusable across runs) and **run-attached** filtering via Qdrant payload filters (`document_id IN [...]` or `workspace_id = ...`).

## Consequences
- **Positive**: Fast API upload responses; path-traversal immunity; clean upgrade path from local volume to S3/MinIO.
- **Negative**: Single-node local volume requires shared mount between `api` and `worker` containers in Docker Compose (easily handled via named Docker volume).
