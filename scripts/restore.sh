#!/usr/bin/env bash
set -euo pipefail

# Layer 10 Restore Script: Restores PostgreSQL dump, Qdrant snapshots, and uploads archive.
# Usage: ./scripts/restore.sh <BACKUP_DIR>

BACKUP_ROOT="${1:?Usage: ./scripts/restore.sh <BACKUP_DIR>}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-researcher-postgres}"
POSTGRES_USER="${POSTGRES_USER:-researcher}"
POSTGRES_DB="${POSTGRES_DB:-researcher}"
QDRANT_URL="${QDRANT_URL:-http://127.0.0.1:6333}"
QDRANT_COLLECTIONS="${QDRANT_COLLECTIONS:-document_chunks knowledge_entries}"
UPLOADS_DIR="${UPLOADS_DIR:-./data/uploads}"

if [ ! -f "${BACKUP_ROOT}/postgres.dump" ]; then
  echo "[restore] Missing ${BACKUP_ROOT}/postgres.dump" >&2
  exit 1
fi

echo "[restore] Restoring PostgreSQL database '${POSTGRES_DB}'..."
docker exec -i "${POSTGRES_CONTAINER}" pg_restore \
  -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" --clean --if-exists \
  < "${BACKUP_ROOT}/postgres.dump"

for collection in ${QDRANT_COLLECTIONS}; do
  snap_file="${BACKUP_ROOT}/qdrant_${collection}.snapshot"
  if [ -f "${snap_file}" ]; then
    echo "[restore] Uploading & recovering Qdrant snapshot for '${collection}'..."
    curl -fsS -X POST "${QDRANT_URL}/collections/${collection}/snapshots/upload?priority=snapshot" \
      -F "snapshot=@${snap_file}" >/dev/null
  fi
done

if [ -f "${BACKUP_ROOT}/uploads.tar.gz" ]; then
  echo "[restore] Restoring uploads directory to '${UPLOADS_DIR}'..."
  mkdir -p "${UPLOADS_DIR}"
  tar -xzf "${BACKUP_ROOT}/uploads.tar.gz" -C "${UPLOADS_DIR}"
fi

echo "[restore] Verifying database connectivity & table presence..."
docker exec "${POSTGRES_CONTAINER}" psql -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
  -c "SELECT COUNT(*) AS tables FROM information_schema.tables WHERE table_schema = 'public';"

echo "[restore] Restore drill completed successfully from ${BACKUP_ROOT}"
