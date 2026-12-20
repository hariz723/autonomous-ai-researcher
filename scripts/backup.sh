#!/usr/bin/env bash
set -euo pipefail

# Layer 10 Backup Script: PostgreSQL dump, Qdrant snapshots, and uploads volume archive.
# Usage: ./scripts/backup.sh [OUTPUT_DIR]

BACKUP_ROOT="${1:-./backups/$(date -u +%Y%m%dT%H%M%SZ)}"
POSTGRES_CONTAINER="${POSTGRES_CONTAINER:-researcher-postgres}"
POSTGRES_USER="${POSTGRES_USER:-researcher}"
POSTGRES_DB="${POSTGRES_DB:-researcher}"
QDRANT_URL="${QDRANT_URL:-http://127.0.0.1:6333}"
QDRANT_COLLECTIONS="${QDRANT_COLLECTIONS:-document_chunks knowledge_entries}"
UPLOADS_DIR="${UPLOADS_DIR:-./data/uploads}"

mkdir -p "${BACKUP_ROOT}"
echo "[backup] Writing backup artifacts to ${BACKUP_ROOT}"

echo "[backup] Dumping PostgreSQL database '${POSTGRES_DB}'..."
docker exec "${POSTGRES_CONTAINER}" pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc \
  > "${BACKUP_ROOT}/postgres.dump"

for collection in ${QDRANT_COLLECTIONS}; do
  echo "[backup] Creating Qdrant snapshot for '${collection}'..."
  snap_json="$(curl -fsS -X POST "${QDRANT_URL}/collections/${collection}/snapshots")"
  snap_name="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["result"]["name"])' <<< "${snap_json}")"
  curl -fsS "${QDRANT_URL}/collections/${collection}/snapshots/${snap_name}" \
    -o "${BACKUP_ROOT}/qdrant_${collection}.snapshot"
done

if [ -d "${UPLOADS_DIR}" ]; then
  echo "[backup] Archiving uploads directory '${UPLOADS_DIR}'..."
  tar -czf "${BACKUP_ROOT}/uploads.tar.gz" -C "${UPLOADS_DIR}" .
else
  echo "[backup] No local uploads directory at '${UPLOADS_DIR}'; skipping uploads archive."
fi

cat > "${BACKUP_ROOT}/manifest.json" <<EOF
{
  "created_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "postgres_db": "${POSTGRES_DB}",
  "qdrant_collections": "${QDRANT_COLLECTIONS}"
}
EOF

echo "[backup] Completed successfully at ${BACKUP_ROOT}"
