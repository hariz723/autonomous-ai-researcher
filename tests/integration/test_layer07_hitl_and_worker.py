"""Integration tests for Layer 07 ResearchWorker, HITL optimistic locking, and Knowledge gate."""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from qdrant_client import AsyncQdrantClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.cache.coordination import RESEARCH_QUEUE, RedisCoordinator
from app.cache.event_bus import RunEventBus
from app.cache.redis_client import RedisManager
from app.core.config import Settings
from app.core.exceptions import ConflictError
from app.core.security import hash_password
from app.db.repositories.knowledge_repo import KnowledgeRepository
from app.db.repositories.quality_repo import QualityRepository
from app.db.repositories.research_repo import ResearchRepository
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.workspace_repo import WorkspaceRepository
from app.memory.qdrant_collections import KnowledgeVectorStore, QdrantCollectionManager
from app.orchestration.crews import PartialRegenerationPackage
from app.orchestration.revision import RevisionTriagePlan
from app.orchestration.schemas import (
    AnalysisSynthesis,
    CandidateKnowledgeClaim,
    ConsolidatedEvidenceBundle,
    EvaluationIssue,
    EvaluationScorecard,
    EvidenceItem,
    FactCheckReport,
    KnowledgeReconciliationResult,
    PartialSectionPatch,
    ReportSection,
    ResearchPlan,
    ResponsibleAgentRole,
    SectionEvaluation,
    StructuredResearchReport,
    SubQuestion,
)
from app.orchestration.state import ResearchFlowState
from app.services.hitl_service import HITLDecisionInput, HITLService
from app.workers.research_worker import ResearchWorker

TEST_DB_NAME = "researcher_layer07_test"
ADMIN_DB_URL = "postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/researcher"
TEST_DB_URL = (
    f"postgresql+asyncpg://researcher:researcher_dev_password@localhost:5432/{TEST_DB_NAME}"
)


class _DeterministicEmbedder:
    model_name = "deterministic-l7-embedder"
    dimensions = 64

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for txt in texts:
            vec = [0.0] * self.dimensions
            for idx, ch in enumerate(txt.lower().encode("utf-8")):
                vec[idx % self.dimensions] += ((ch % 29) + 1) / 30.0
            norm = sum(v * v for v in vec) ** 0.5 or 1.0
            vectors.append([v / norm for v in vec])
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text]))[0]


class _IntegrationTargetedExecutor:
    """Deterministic TargetedCrewExecutor: initial QA fail -> targeted patch -> pass."""

    def __init__(self) -> None:
        self.qa_runs = 0

    async def run_planning(self, state: ResearchFlowState) -> ResearchPlan:
        return ResearchPlan(
            objective="Verify Layer 07 HITL & Targeted Self-Correction",
            sub_questions=[
                SubQuestion(
                    question_id="SQ-1",
                    question="Verify Qdrant isolation",
                    target_tracks=["rag"],
                    required=True,
                )
            ],
            required_tracks=["rag"],
        )

    async def run_research(self, state: ResearchFlowState) -> ConsolidatedEvidenceBundle:
        return ConsolidatedEvidenceBundle(
            items=[
                EvidenceItem(
                    citation_id="C-001",
                    source_type="document",
                    source_ref="doc-1",
                    title="Spec",
                    excerpt="Workspace filter enforced on every query.",
                )
            ],
            coverage_by_subquestion={"SQ-1": ["C-001"]},
        )

    async def run_analysis(self, state: ResearchFlowState) -> AnalysisSynthesis:
        return AnalysisSynthesis(technical_findings=["Isolation verified [C-001]."])

    async def run_knowledge(
        self, state: ResearchFlowState
    ) -> tuple[KnowledgeReconciliationResult | None, StructuredResearchReport]:
        return (
            KnowledgeReconciliationResult(),
            StructuredResearchReport(
                title="HITL Audit Report",
                executive_summary="Workspace isolation verified [C-001].",
                methodology="Integration audit [C-001].",
                sections=[
                    ReportSection(
                        section_id="sec_1",
                        title="Isolation",
                        markdown_body="Qdrant enforces workspace_id [C-001].",
                        citation_ids=["C-001"],
                    ),
                    ReportSection(
                        section_id="sec_2",
                        title="Thresholds",
                        markdown_body="Needs citation on self-correction threshold.",
                        citation_ids=[],
                    ),
                ],
                citations=[
                    EvidenceItem(
                        citation_id="C-001",
                        source_type="document",
                        source_ref="doc-1",
                        title="Spec",
                        excerpt="Workspace filter enforced on every query.",
                    )
                ],
                candidate_claims=[
                    CandidateKnowledgeClaim(
                        claim_text="Qdrant enforces workspace_id filtering on every query.",
                        topic="Security",
                        supporting_citation_ids=["C-001"],
                        confidence=0.95,
                    )
                ],
            ),
        )

    async def run_qa(
        self, state: ResearchFlowState
    ) -> tuple[FactCheckReport | None, EvaluationScorecard]:
        self.qa_runs += 1
        if self.qa_runs == 1:
            return (
                FactCheckReport(verified_count=1, unverified_critical_count=1),
                EvaluationScorecard(
                    iteration_number=1,
                    grounding_score=0.60,
                    completeness_score=0.70,
                    consistency_score=0.85,
                    overall_score=0.685,
                    fact_check_summary={
                        "verified": 1,
                        "contradicted": 0,
                        "unverified_critical": 1,
                    },
                    section_evaluations=[
                        SectionEvaluation(
                            section_id="sec_1",
                            section_title="Isolation",
                            passed=True,
                            grounding_score=0.95,
                            completeness_score=0.95,
                        ),
                        SectionEvaluation(
                            section_id="sec_2",
                            section_title="Thresholds",
                            passed=False,
                            grounding_score=0.25,
                            completeness_score=0.45,
                            issue_ids=["ISS-1"],
                        ),
                    ],
                    issues=[
                        EvaluationIssue(
                            issue_id="ISS-1",
                            issue_type="missing_citation",
                            severity="critical",
                            target_section_id="sec_2",
                            responsible_agent="rag_retrieval_agent",
                            claim_or_gap_excerpt="Missing threshold citation",
                            actionable_feedback="Cite MAX_SELF_CORRECTION_ITERATIONS=2.",
                            suggested_queries=["MAX_SELF_CORRECTION_ITERATIONS"],
                            requires_new_evidence=True,
                        )
                    ],
                    passed=False,
                    recommended_action="auto_revise",
                ),
            )
        return (
            FactCheckReport(verified_count=2),
            EvaluationScorecard(
                iteration_number=2,
                grounding_score=0.92,
                completeness_score=0.90,
                consistency_score=0.94,
                overall_score=0.917,
                fact_check_summary={"verified": 2, "contradicted": 0, "unverified_critical": 0},
                section_evaluations=[
                    SectionEvaluation(
                        section_id="sec_1",
                        section_title="Isolation",
                        passed=True,
                        grounding_score=0.95,
                        completeness_score=0.95,
                    ),
                    SectionEvaluation(
                        section_id="sec_2",
                        section_title="Thresholds",
                        passed=True,
                        grounding_score=0.90,
                        completeness_score=0.90,
                    ),
                ],
                passed=True,
                recommended_action="pass_to_hitl",
            ),
        )

    async def run_targeted_evidence(
        self,
        state: ResearchFlowState,
        agent_role: ResponsibleAgentRole,
        issues: list[EvaluationIssue],
    ) -> list[EvidenceItem]:
        return [
            EvidenceItem(
                citation_id="C-002",
                source_type="document",
                source_ref="doc-2",
                title="Config Spec",
                excerpt="MAX_SELF_CORRECTION_ITERATIONS defaults to 2.",
            )
        ]

    async def run_targeted_analysis(
        self, state: ResearchFlowState, issues: list[EvaluationIssue]
    ) -> AnalysisSynthesis:
        return state.analysis_synthesis or AnalysisSynthesis()

    async def run_partial_regeneration(
        self, state: ResearchFlowState, triage: RevisionTriagePlan
    ) -> PartialRegenerationPackage:
        return PartialRegenerationPackage(
            patches=[
                PartialSectionPatch(
                    section_id="sec_2",
                    updated_markdown_body="Self-correction iterations default to 2 [C-002].",
                    updated_citation_ids=["C-002"],
                )
            ]
        )


async def _exec_admin_sql(sql: str) -> None:
    engine = create_async_engine(ADMIN_DB_URL, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    f"WHERE datname = '{TEST_DB_NAME}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(text(sql))
    finally:
        await engine.dispose()


@pytest.fixture
async def layer07_env() -> AsyncIterator[
    tuple[Settings, async_sessionmaker[AsyncSession], RedisManager, AsyncQdrantClient, str]
]:
    await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")
    await _exec_admin_sql(f"CREATE DATABASE {TEST_DB_NAME}")

    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    know_col = f"test_l7_knowledge_{uuid.uuid4().hex[:8]}"
    settings = Settings(
        env="test",
        database_url=TEST_DB_URL,
        redis_url="redis://localhost:6379/12",
        qdrant_url="http://localhost:6333",
        qdrant_knowledge_collection=know_col,
        ollama_embedding_dim=64,
        allow_self_approval=False,
    )
    engine = create_async_engine(TEST_DB_URL, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    redis_mgr = RedisManager(settings)
    await redis_mgr.client.flushdb()
    qdrant = AsyncQdrantClient(url=settings.qdrant_url, timeout=10.0, check_compatibility=False)
    await QdrantCollectionManager(qdrant, knowledge_collection=know_col).ensure_collections(64)

    try:
        yield settings, session_factory, redis_mgr, qdrant, know_col
    finally:
        await qdrant.delete_collection(know_col)
        await qdrant.close()
        await redis_mgr.client.flushdb()
        await redis_mgr.close()
        await engine.dispose()
        await _exec_admin_sql(f"DROP DATABASE IF EXISTS {TEST_DB_NAME}")


@pytest.mark.asyncio
async def test_research_worker_hitl_optimistic_lock_and_knowledge_commit(layer07_env) -> None:
    settings, session_factory, redis_mgr, qdrant, know_col = layer07_env
    coord = RedisCoordinator(redis_mgr.client)
    event_bus = RunEventBus(redis_mgr.client)
    know_store = KnowledgeVectorStore(qdrant, collection_name=know_col)
    embedder = _DeterministicEmbedder()
    executor = _IntegrationTargetedExecutor()

    async with session_factory() as db:
        researcher = await UserRepository(db).create(
            email="res@layer07.local",
            password_hash=hash_password("SecretPass123!"),
            full_name="Researcher",
            role="researcher",
        )
        reviewer = await UserRepository(db).create(
            email="rev@layer07.local",
            password_hash=hash_password("SecretPass123!"),
            full_name="Reviewer",
            role="reviewer",
        )
        ws = await WorkspaceRepository(db).create_workspace_with_owner(
            name="Layer 07 WS", slug="l7-ws", owner_id=researcher.id
        )
        _req, sess = await ResearchRepository(db).create_request_and_session(
            workspace_id=ws.id,
            user_id=researcher.id,
            title="Layer 07 Verification",
            prompt="Audit HITL and targeted revision",
            execution_mode="autonomous",
        )
        await db.commit()

    worker = ResearchWorker(
        session_factory=session_factory,
        settings=settings,
        executor_factory=lambda _s: executor,
        redis_coordinator=coord,
        event_bus=event_bus,
        knowledge_store=know_store,
        embedder=embedder,
    )

    # 1. Worker executes initial run -> self-corrects -> pauses at awaiting_approval
    await coord.enqueue_job(
        RESEARCH_QUEUE,
        {"job_type": "start_run", "session_id": str(sess.id), "workspace_id": str(ws.id)},
    )
    assert await worker.run_once(timeout_seconds=1) is True

    async with session_factory() as db:
        sess_after = await ResearchRepository(db).get_session(sess.id, workspace_id=ws.id)
        assert sess_after is not None
        assert sess_after.status == "awaiting_approval"
        assert sess_after.self_correction_count == 1
        evals = await QualityRepository(db).list_session_evaluations(sess.id)
        assert len(evals) == 2
        rep = await QualityRepository(db).get_latest_session_report(sess.id, workspace_id=ws.id)
        assert rep is not None
        assert rep.approval_status == "pending_approval"

        # 2. Reviewer approves with optimistic lock; concurrent stale version raises 409 Conflict
        hitl = HITLService(
            db_session=db,
            settings=settings,
            redis_coordinator=coord,
            event_bus=event_bus,
        )
        with pytest.raises(ConflictError):
            await hitl.submit_decision(
                workspace_id=ws.id,
                session_id=sess.id,
                actor=reviewer,
                payload=HITLDecisionInput(
                    gate_type="report_approval",
                    decision="approved",
                    expected_version=999,
                ),
            )
        outcome = await hitl.submit_decision(
            workspace_id=ws.id,
            session_id=sess.id,
            actor=reviewer,
            payload=HITLDecisionInput(
                gate_type="report_approval",
                decision="approved",
                feedback="Approved after targeted revision",
                expected_version=sess_after.version,
            ),
        )
        assert outcome.status == "finalizing"
        assert outcome.enqueued_resume is True

    # 3. Worker resumes -> marks completed & commits verified knowledge to Postgres + Qdrant
    assert await worker.run_once(timeout_seconds=1) is True

    async with session_factory() as db:
        final_sess = await ResearchRepository(db).get_session(sess.id, workspace_id=ws.id)
        assert final_sess is not None
        assert final_sess.status == "completed"
        entries, total = await KnowledgeRepository(db).list_entries(workspace_id=ws.id)
        assert total == 1
        assert entries[0].topic == "Security"
        approvals = await QualityRepository(db).list_approval_history(sess.id)
        assert len(approvals) == 1
        assert approvals[0].decision == "approved"
