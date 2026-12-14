# Layer 06: RAG Knowledge System (Qdrant + Ollama)

**Layer:** Layer 06 — RAG Knowledge System  
**Status:** Draft for Review  
**Last Updated:** 2026-12-14  
**Related Artifacts:** [architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture.md), [layer-03-multi-agent-architecture.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-03-multi-agent-architecture.md), [database-schema.md](file:///home/hari/projects/autonomous-ai-researcher/specs/database-schema.md), [layer-05-tools-and-mcp-integration.md](file:///home/hari/projects/autonomous-ai-researcher/specs/architecture/layer-05-tools-and-mcp-integration.md), [progress.md](file:///home/hari/projects/autonomous-ai-researcher/progress.md)

> **API Verification Note:** Neither `qdrant-client` nor `crewai` is installed in the local Python environment yet. Qdrant hybrid query APIs (`client.query_points`, `models.Prefetch`, `models.FusionQuery`, `models.Fusion.RRF`, `models.SparseVectorParams`, `models.Modifier.IDF`) and Ollama `/api/embed` batch semantics below are verified against current official documentation. No application code has been written.

---

## 1. End-to-End RAG Pipeline Overview

```mermaid
flowchart TB
    subgraph Ingestion["Offline / Async Ingestion Pipeline (Worker)"]
        U["Upload (PDF, TXT, MD, DOCX)"] --> V["Validate MIME, Size & SHA-256 Dedup/Versioning"]
        V --> EX["Format-Specific Text Extractor"]
        EX --> CL["Cleaner & Injection Sanitizer"]
        CL --> CH["Structure-Aware Chunker (size + overlap)"]
        CH --> ME["Metadata Enricher"]
        ME --> EM["OllamaEmbeddingProvider (/api/embed batch)"]
        ME --> SP["Sparse Lexical Encoder (BM25 / Token TF)"]
        EM --> QDUp["Qdrant Upsert (dense + sparse + payload)"]
        SP --> QDUp
    end

    subgraph Retrieval["Online Retrieval Pipeline (RAG Retrieval Agent -> RAGService)"]
        AG["RAG Retrieval Agent"] --> Tool["QdrantRetrievalTool (BaseTool, tenant-bound)"]
        Tool --> QEmbed["Embed Query (Ollama) + Sparse Query"]
        QEmbed --> QSearch["Qdrant query_points (Prefetch Dense + Sparse + RRF Fusion + Access Filter)"]
        QSearch --> Fallback{"Hits >= min_hits & score >= threshold?"}
        Fallback -->|"No"| FBLadder["Fallback Ladder (Threshold Relax -> Workspace -> Long-Term Knowledge -> Gap)"]
        Fallback -->|"Yes"| RR["Reranker (Lexical/Title + Optional CrossEncoder/Ollama)"]
        FBLadder --> RR
        RR --> CC["Context Builder (Dedup + ±1 Window Expansion + Token Budget + Fencing)"]
        CC --> CIT["Register Source Citations (C-XXX) -> Agent Observation"]
    end
```

---

## 2. Document Ingestion & Text Extraction (`PDF`, `TXT`, `MD`, `DOCX`)

### 2.1 Format Support & Extractor Matrix

| Format | Allowed MIME Types | Extractor Strategy | Structural Metadata Preserved |
| :--- | :--- | :--- | :--- |
| **PDF** (`.pdf`) | `application/pdf` | `pymupdf` (`fitz`) primary / `pypdf` fallback; page-by-page extraction with reading-order sorting | `page_number`, PDF bookmarks/headings, table markdown approximation |
| **Markdown** (`.md`) | `text/markdown`, `text/plain` | UTF-8 decoder + Markdown heading AST/regex parser (`#`, `##`, `###`) | `section_heading` hierarchy breadcrumb (`H1 > H2 > H3`) |
| **Plain Text** (`.txt`) | `text/plain` | `charset-normalizer` / UTF-8 strict decode with replacement fallback | Paragraph offsets, filename title |
| **Word** (`.docx`) | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` | `python-docx` paragraph + style + table iterator | Word heading styles (`Heading 1`–`Heading 3`), tables converted to Markdown rows |

### 2.2 Ingestion Guardrails
- **Empty / Scanned Document Detection**: If extracted printable characters `< 30` (e.g., scanned image-only PDF without OCR), mark document `status = "failed"` with `"No extractable text found; OCR is not enabled in v1"` rather than indexing empty vectors.
- **Size & Page Caps**: Enforce `MAX_UPLOAD_SIZE_MB` (default `50 MB`) and `MAX_INGEST_PAGES` (default `1000`) to protect worker memory.

---

## 3. Document Cleaning & Normalization

Before chunking, raw extracted text passes through a deterministic cleaning pipeline:
1. **Unicode Normalization**: Apply `unicodedata.normalize("NFC", text)`.
2. **Control & Bidirectional Character Stripping**: Remove null bytes, non-printable control characters (preserving `\n`, `\t`), zero-width obfuscation characters (`U+200B`–`U+200F`), and bidirectional override characters (`U+202A`–`U+202E`) used in prompt-injection hiding.
3. **PDF Artifact Cleanup**:
   - De-hyphenate line-break word splits (`"architec-\nture"` -> `"architecture"`).
   - Detect and suppress repeated identical single-line headers/footers/page numbers appearing on `> 60%` of pages.
4. **Whitespace Normalization**: Collapse 3+ consecutive newlines to `\n\n` and redundant spaces while preserving Markdown tables and list indentation.

---

## 4. Chunking Configuration & Strategy

### 4.1 Configuration Parameters (`core/config.py`)

| Parameter | Default | Allowed Range | Rationale |
| :--- | :--- | :--- | :--- |
| `RAG_CHUNK_SIZE_TOKENS` | `512` | `128`–`1024` | Fits comfortably inside local Ollama embedding context (`nomic-embed-text` / `mxbai-embed-large`) with high semantic focus |
| `RAG_CHUNK_OVERLAP_TOKENS` | `80` | `0`–`256` | ~15% overlap preserves cross-boundary sentences and entity references |
| `RAG_MIN_CHUNK_CHARS` | `60` | `20`–`200` | Drops noisy trailing fragments unless document total `< 60` chars |
| `RAG_MAX_CHUNKS_PER_DOC` | `5000` | `100`–`20000` | Bounds indexing cost per upload |

### 4.2 Structure-Aware Splitting Rules
1. **Hierarchical Separators**: Split recursively on: Markdown headings (`\n## `, `\n### `) -> paragraph breaks (`\n\n`) -> line breaks (`\n`) -> sentence boundaries (`. `, `? `, `! `) -> word spaces.
2. **Heading & Table Preservation**:
   - Prepend the active `section_heading` breadcrumb to each chunk's text context (or metadata) so short sub-sections retain semantic meaning.
   - Keep Markdown tables intact within a single chunk whenever table size `<= 1.5 * RAG_CHUNK_SIZE_TOKENS`; otherwise split by table rows while repeating the header row on every split chunk.
3. **Token Estimation**: Use fast deterministic tokenizer/word-multiplier estimator aligned with embedding model limits (hard cap per chunk `<= 512` tokens / `2048` chars to prevent Ollama truncation).

---

## 5. Metadata Extraction

Each chunk emits a typed `ChunkMetadata` payload stored in Qdrant alongside the chunk text:
- **Access & Ownership**: `workspace_id` (`UUID str`), `owner_id` (`UUID str`), `visibility` (`"private" | "workspace"`).
- **Document & Versioning**: `document_id` (`UUID str`), `document_family_id` (`UUID str`), `version_number` (`int`), `is_latest` (`bool`), `source_title` (`str`), `mime_type` (`str`).
- **Location & Provenance**: `chunk_index` (`int`), `page_number` (`int | None`), `section_heading` (`str | None`), `char_start` (`int`), `char_end` (`int`), `token_count` (`int`).
- **Integrity**: `content_hash` (`sha256` of normalized chunk text), `embedding_model` (`str`), `ingested_at` (`ISO-8601`).

---

## 6. Embedding Model Interface & Vector Dimensions

### 6.1 `EmbeddingProvider` Protocol
```python
class EmbeddingProvider(Protocol):
    model_name: str
    dimensions: int

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    async def embed_query(self, text: str) -> list[float]: ...
```

### 6.2 `OllamaEmbeddingProvider` Specifications
- **Endpoint**: Calls Ollama `POST {OLLAMA_BASE_URL}/api/embed` with batched `input: list[str]` (`EMBED_BATCH_SIZE = 32`, HTTP timeout `30s`, retries `2` with exponential backoff).
- **Configurable Models & Vector Dimensions**:

| Env Config (`OLLAMA_EMBEDDING_MODEL`) | Native Dimensions (`OLLAMA_EMBEDDING_DIM`) | Notes |
| :--- | :--- | :--- |
| `nomic-embed-text` *(recommended default)* | `768` | Fast local footprint, strong retrieval quality (`8k` context) |
| `mxbai-embed-large` | `1024` | Higher accuracy on dense technical/English text |
| `bge-m3` | `1024` | Strong multilingual + long-document support |
| `all-minilm` | `384` | Ultra-lightweight CPU-friendly fallback |

- **Startup Dimension Verification & Model Change Migration**:
  - On Worker/API startup, query Ollama `/api/embed` with a probe string (`"dimension check"`) and verify `len(vector) == existing_qdrant_dense_size`.
  - If an administrator changes `OLLAMA_EMBEDDING_MODEL` to a model with different dimensions or incompatible vector space, create a new versioned collection (`document_chunks_v{N}_{model}`), enqueue background re-embedding of active documents, and atomically switch the Qdrant collection alias `document_chunks` once complete—preventing mixed-model vector corruption.

---

## 7. Qdrant Collection Structure

Using Qdrant's named dense + sparse vectors (`qdrant_client.http.models`):

- **Collection Alias**: `document_chunks` (pointing to physical versioned collection, e.g., `document_chunks_v1_nomic_768`).
- **Vector Configuration**:
  - `"dense"`: `VectorParams(size=OLLAMA_EMBEDDING_DIM, distance=Distance.COSINE)`
  - `"sparse"`: `SparseVectorParams(modifier=Modifier.IDF)` *(Qdrant computes dynamic IDF weighting for BM25-equivalent lexical scoring)*
- **Deterministic Point ID**: `str(uuid5(NAMESPACE_RAG, f"{document_id}:{chunk_index}"))` -> ensures idempotent retries and safe re-indexing without duplicate points.
- **Explicit Payload Indexes** (created at collection initialization):
  - `workspace_id` (`PayloadSchemaType.KEYWORD`)
  - `owner_id` (`PayloadSchemaType.KEYWORD`)
  - `visibility` (`PayloadSchemaType.KEYWORD`)
  - `document_id` (`PayloadSchemaType.KEYWORD`)
  - `document_family_id` (`PayloadSchemaType.KEYWORD`)
  - `is_latest` (`PayloadSchemaType.BOOL`)
  - `version_number` (`PayloadSchemaType.INTEGER`)
- **HNSW Parameters**: `m=16`, `ef_construct=128`; `on_disk_payload=True` option for large repositories.

---

## 8. Retrieval Pipeline: Semantic, Metadata Filtering, Hybrid & Reranking

### 8.1 Semantic & Hybrid Search (`client.query_points`)
- **Query Mode Selection**:
  - **Hybrid Mode (Default for Research Queries)**: Combines dense semantic vector (`using="dense"`, `Prefetch(limit=30)`) + sparse BM25-IDF vector (`using="sparse"`, `Prefetch(limit=30)`) fused via `models.FusionQuery(fusion=models.Fusion.RRF)` returning top `30` candidates. Excels when queries mix conceptual meaning with exact identifiers, acronyms, error codes, or product names (e.g., `"RFC-7807"`, `"PostgreSQL 16"`, `"Qwen2.5-14B"`).
  - **Dense-Only Mode**: Used for pure conceptual similarity or when sparse tokenization yields empty tokens.
- **Sparse Vector Generation**: Lightweight deterministic BM25-compatible term tokenizer + stable feature-hashing (`murmur3`/`blake2b` -> positive 32-bit index + sublinear term-frequency `1 + log(tf)`), requiring zero extra model download while integrating natively with Qdrant `Modifier.IDF`.

### 8.2 Metadata Filtering & User-Level Document Access Control
Every Qdrant `Prefetch` and `query_points` call receives a server-built `models.Filter`:
1. **Mandatory Tenant Boundary**: `workspace_id == ctx.workspace_id`.
2. **User-Level Visibility Rule**:
   - Match `visibility == "workspace"` **OR** (`visibility == "private"` **AND** `owner_id == ctx.user_id`).
3. **Version Rule**: Default `is_latest == True` (unless caller explicitly requests a pinned historical `document_id` from an older report).
4. **Scope Filter**: If the research run specifies `attached_document_ids`, enforce `document_id IN authorized_attached_ids`.

### 8.3 Reranking (`Reranker` Interface)
The `30` RRF candidates pass through a pluggable `Reranker`:
1. **Default (`HybridCompositeReranker`, fast & local)**:
   - Combines normalized RRF score (`0.65`), exact query-term & section-heading phrase overlap (`0.25`), and latest-version/recency boost (`0.10`), plus **Maximal Marginal Relevance (MMR)** diversity penalty (`lambda=0.8`) to avoid returning 8 nearly identical chunks from one paragraph.
2. **Optional Cross-Encoder / Ollama Reranker (`RERANKER_MODE=cross_encoder`)**:
   - Supports an optional local cross-encoder (`bge-reranker-base` / Ollama scoring prompt) on top `20` candidates when GPU headroom permits.
- Returns top `K` (`default=8`, max `20`) chunks.

---

## 9. Context Construction & Source Citation

1. **Deduplication**: Drop duplicate chunks sharing the same `content_hash` across attached documents.
2. **Adjacent Context Expansion**: When `RAG_EXPAND_NEIGHBORS=True` and budget allows, fetch `chunk_index - 1` / `chunk_index + 1` of top-3 highest-ranked chunks from Qdrant (`filter: document_id + chunk_index`) so truncated sentences or table captions are complete.
3. **Token-Budget Packing**: Pack chunks greedily in descending relevance order up to `MAX_RAG_CONTEXT_TOKENS = 4000` (configurable per LLM context window).
4. **Prompt-Injection Fencing & Citation Registration**:
   - Register each selected chunk in the session's `CitationRegistry` (`source_citations` table) with a deterministic code `[C-001]`, `[C-002]`, ...
   - Format context returned to the agent inside `<untrusted_source>` fences (`Layer 05`):
     ```xml
     <untrusted_source citation_id="C-004" title="Architecture_Spec.pdf" page="12" section="3.2 Security" score="0.84">
     [Chunk text...]
     </untrusted_source>
     ```
   - Agents cite `[C-004]`; UI Citation Inspector resolves `[C-004]` directly to `document_id`, `version_number`, `page_number`, `section_heading`, and verbatim `excerpt`.

---

## 10. Document Versioning & Duplicate Detection

1. **Exact Duplicate Detection**:
   - On upload, compute `sha256_hash` of raw bytes.
   - Within the same `workspace_id` (and same visibility scope), if an active `indexed` document has identical `sha256_hash`:
     - If uploaded as a standalone upload -> return existing `document_id` (`deduplicated=True`, `200 OK`) instead of wasting Ollama embedding compute.
     - If uploaded with a new `document_family_id` or explicit `as_new_version=True` on an existing document whose content differs -> create `version_number = prev + 1`.
2. **Document Versioning (`document_family_id`)**:
   - Replacing/updating a named document creates a new `documents` row (`new document_id`, incremented `version_number`, `is_latest=True`) and sets `is_latest=False` on prior versions in PostgreSQL AND updates Qdrant payload (`set_payload(payload={"is_latest": False}, points=Filter(document_id == old_id))`).
   - **Benefit**: Old research reports keep intact historical citations pointing to `version_number=1`, while new RAG searches automatically retrieve only `is_latest == True`!
   - *(Schema note: `documents` in `specs/database-schema.md` will include `document_family_id`, `version_number`, `is_latest`, and `visibility` in Implementation Layer).*

---

## 11. Retrieval Fallback Strategy

When primary retrieval returns `0` chunks or `max_score < RAG_MIN_SCORE` (`0.35`):

| Fallback Step | Trigger | Action | Guardrail |
| :--- | :--- | :--- | :--- |
| **Step 1: Query Reformulation + Threshold Relax** | Top score `< 0.35` or `0` hits on attached docs | Lower threshold to `0.20`, run pure sparse BM25 + dense RRF with query sub-keywords | Mark results `low_confidence=True` |
| **Step 2: Workspace Library Expansion** | Still `< 2` relevant chunks & `allow_workspace_fallback=True` | Expand filter from `attached_document_ids` to all user-accessible `workspace_id` docs (`is_latest=True`) | Respect `visibility` (`private` vs `workspace`) |
| **Step 3: Long-Term Knowledge Check** | Document RAG insufficient | Query Qdrant `knowledge_entries` (`workspace_id`, `status="active"`) | Verify timestamp freshness |
| **Step 4: Structural Doc Scan / External Search** | Still insufficient | Escalate to `Document Analysis Agent` (`read_pdf_content` outline/pages) or `Web Search Agent` | Only if external search allowed by request |
| **Step 5: Explicit Gap Declaration** | All tiers empty | Return `status="no_relevant_evidence"` and add gap to `ConsolidatedEvidenceBundle.identified_gaps` | Never pad context with irrelevant noise or hallucinate |

---

## 12. How the `RAG Retrieval Agent` Accesses This Pipeline

1. **Tool Boundary**: `RAG Retrieval Agent` invokes `search_qdrant_knowledge` (`QdrantRetrievalTool`, `Layer 05`), which delegates directly to `RAGService.retrieve(ctx, query, options)`.
2. **Context Binding**: At Crew kickoff, `AutonomousResearchFlow` instantiates `QdrantRetrievalTool` with an immutable `SessionRetrievalContext(workspace_id, user_id, session_id, attached_document_ids, allow_workspace_fallback)`—the agent **cannot** pass or modify `workspace_id` or `user_id` in tool arguments.
3. **Multi-Query Execution**: For complex sub-questions in `ResearchPlan`, `RAG Retrieval Agent` decomposes the sub-question into 2–3 targeted semantic/keyword queries, calls `search_qdrant_knowledge`, inspects returned `<untrusted_source>` snippets and relevance scores, triggers `Document Analysis Agent` follow-up if needed, and outputs `RAGRetrievalBundle` with registered `[C-XXX]` citations.

---

## 13. Evaluation Strategy: Retrieval Quality & Answer Faithfulness

### 13.1 Offline Retrieval & Faithfulness Benchmark (`tests/evaluation/` via Pytest)
Maintains a versioned golden evaluation dataset (`topic`, `documents`, `queries`, `expected_chunk_ids`, `reference_facts`):

| Dimension | Metric | Target Baseline | Measurement Method |
| :--- | :--- | :--- | :--- |
| **Retrieval Coverage** | **Hit Rate@8** | `>= 0.90` | Fraction of golden queries where >= 1 ground-truth chunk appears in top 8 |
| **Retrieval Completeness** | **Context Recall@8** | `>= 0.80` | Fraction of required ground-truth facts covered by retrieved top-8 context |
| **Ranking Quality** | **MRR / NDCG@8** | `MRR >= 0.70` | Rank position of first relevant chunk; measures RRF + Reranker effectiveness |
| **Retrieval Precision** | **Context Precision@8** | `>= 0.65` | Ratio of relevant chunks vs. noise in top-8 context |
| **Answer Faithfulness** | **Claim Grounding Rate** | `>= 0.92` | Fraction of generated claims entailed by retrieved `<untrusted_source>` context (verified via NLI/LLM-as-judge) |
| **Citation Accuracy** | **Citation Precision** | `>= 0.95` | Fraction of `[C-XXX]` markers that exist and genuinely support the attached sentence |

### 13.2 Online Production Evaluation (Per Research Run)
- **Automated Gate (`Quality Assurance Crew`)**:
  - `Fact Checker Agent` runs `verify_citations` against all report claims and logs `verified_count`, `contradicted_count`, `unverified_critical_count`.
  - `Reviewer Agent` scores `grounding_score`, `completeness_score`, and `consistency_score` in `EvaluationScorecard` (`evaluation_results` table in PostgreSQL).
- **Telemetry & Continuous Improvement (`Langfuse`)**:
  - Record retrieval latency, top RRF score, fallback-tier triggered, and QA `grounding_score` as Langfuse trace scores per `session_id`, enabling prompt/chunk-size/embedding-model A/B comparisons over real workloads.
