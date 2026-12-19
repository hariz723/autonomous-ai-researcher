"""Unit & contract tests for Layer 08 FastAPI routes, SSE, exports, rate limits, & settings."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.api.deps import (
    WorkspaceContext,
    get_current_user,
    get_db_session,
    get_hitl_service,
    get_knowledge_service,
    get_report_export_service,
    get_research_service,
    get_workspace_context,
)
from app.core.config import Settings
from app.core.exceptions import ConflictError
from app.db.models.quality import ResearchReport
from app.db.models.user import User, Workspace
from app.main import create_app
from app.schemas.report import ResearchReportResponse
from app.schemas.run import (
    CreateResearchRunRequest,
    ExecutionTimelineResponse,
    PaginatedRunsResponse,
    ResearchSessionDetail,
    ResearchSessionSummary,
)
from app.schemas.settings import RuntimeConfigSummary
from app.services.hitl_service import HITLDecisionOutcome
from app.services.report_export_service import ReportExportService
from app.services.research_service import ResearchService


def _make_user(role: str = "researcher", uid: uuid.UUID | None = None) -> User:
    return User(
        id=uid or uuid.uuid4(),
        email=f"{role}@test.local",
        full_name=role.title(),
        password_hash="hash",
        role=role,
        is_active=True,
    )


@pytest.mark.asyncio
async def test_report_export_formats_approval_gate_and_watermark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = uuid.uuid4()
    rep_id = uuid.uuid4()
    sess_id = uuid.uuid4()
    now = datetime.now(UTC)

    report_row = ResearchReport(
        id=rep_id,
        session_id=sess_id,
        workspace_id=ws_id,
        report_version=2,
        title="Qdrant Benchmark Report",
        executive_summary="Hybrid RRF improves recall [C-001].",
        structured_payload={
            "methodology": "Controlled benchmark.",
            "sections": [
                {
                    "section_id": "sec_1",
                    "title": "Findings",
                    "markdown_body": "Latency stayed under 25ms [C-001].",
                    "citation_ids": ["C-001"],
                }
            ],
            "limitations": ["Single-node test."],
            "citations": [
                {
                    "citation_id": "C-001",
                    "source_type": "document",
                    "source_ref": "doc-1",
                    "title": "Bench.pdf",
                    "excerpt": "25ms p95",
                }
            ],
        },
        markdown_content="# Qdrant Benchmark Report\n\nLatency stayed under 25ms [C-001].\n",
        approval_status="pending_approval",
        version=1,
        created_at=now,
        updated_at=now,
    )

    class _FakeQualRepo:
        def __init__(self, _db: Any) -> None:
            pass

        async def get_report(self, rid: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            return report_row if rid == rep_id and workspace_id == ws_id else None

        async def list_session_citations(self, sid: uuid.UUID) -> list[Any]:
            return []

    monkeypatch.setattr("app.services.report_export_service.QualityRepository", _FakeQualRepo)

    strict_svc = ReportExportService(
        db_session=SimpleNamespace(),  # type: ignore[arg-type]
        settings=Settings(env="test", require_approval_for_export=True),
    )
    # Pending report blocked when require_approval_for_export=True
    with pytest.raises(Exception) as exc_pending:
        await strict_svc.export_report(report_id=rep_id, workspace_id=ws_id, fmt="markdown")
    assert getattr(exc_pending.value, "status_code", None) == 403

    # Rejected report ALWAYS blocked even if require_approval_for_export=False
    report_row.approval_status = "rejected"
    draft_svc = ReportExportService(
        db_session=SimpleNamespace(),  # type: ignore[arg-type]
        settings=Settings(env="test", require_approval_for_export=False),
    )
    with pytest.raises(Exception) as exc_rej:
        await draft_svc.export_report(report_id=rep_id, workspace_id=ws_id, fmt="pdf")
    assert getattr(exc_rej.value, "status_code", None) == 403

    # Pending report allowed with watermark when require_approval_for_export=False
    report_row.approval_status = "pending_approval"
    md_draft = await draft_svc.export_report(report_id=rep_id, workspace_id=ws_id, fmt="markdown")
    assert b"DRAFT" in md_draft.content
    assert md_draft.filename.endswith("_v2.md")

    # Approved report exports cleanly across all 4 formats
    report_row.approval_status = "approved"
    md_file = await strict_svc.export_report(report_id=rep_id, workspace_id=ws_id, fmt="markdown")
    json_file = await strict_svc.export_report(report_id=rep_id, workspace_id=ws_id, fmt="json")
    pdf_file = await strict_svc.export_report(report_id=rep_id, workspace_id=ws_id, fmt="pdf")
    docx_file = await strict_svc.export_report(report_id=rep_id, workspace_id=ws_id, fmt="docx")

    assert b"DRAFT" not in md_file.content
    assert b'"approval_status": "approved"' in json_file.content
    assert pdf_file.content.startswith(b"%PDF-")
    assert docx_file.content.startswith(b"PK\x03\x04")


@pytest.mark.asyncio
async def test_rate_limit_middleware_429_and_fail_open() -> None:
    settings = Settings(
        env="test",
        rate_limit_enabled=True,
        rate_limit_ip_requests_per_minute=5,
        rate_limit_requests_per_minute=10,
    )
    app = create_app(settings)
    counters: dict[str, int] = {}

    class _FakeRedisClient:
        def __init__(self, *, should_fail: bool = False) -> None:
            self.should_fail = should_fail

        async def incr(self, key: str) -> int:
            if self.should_fail:
                raise ConnectionError("redis down")
            counters[key] = counters.get(key, 0) + 1
            return counters[key]

        async def expire(self, key: str, _ttl: int) -> bool:
            return True

    fake_redis_mgr = SimpleNamespace(client=_FakeRedisClient())
    app.state.redis = fake_redis_mgr
    app.dependency_overrides[get_db_session] = lambda: SimpleNamespace()

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Health endpoints bypass rate limiter
        for _ in range(7):
            hr = await client.get("/api/v1/health/live")
            assert hr.status_code == 200

        # Non-health unauthenticated requests enforce IP cap (5 req/min)
        for _ in range(5):
            r = await client.get("/api/v1/settings/runtime")
            assert r.status_code == 401
        r_limited = await client.get("/api/v1/settings/runtime")
        assert r_limited.status_code == 429
        assert r_limited.headers["retry-after"] == "60"
        assert r_limited.json()["error_code"] == "RATE_LIMITED"

        # Redis failure fails open cleanly instead of 500ing
        fake_redis_mgr.client = _FakeRedisClient(should_fail=True)
        r_open = await client.get("/api/v1/settings/runtime")
        assert r_open.status_code == 401


@pytest.mark.asyncio
async def test_research_service_private_doc_groq_guard_and_sse_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = uuid.uuid4()
    user = _make_user("researcher")
    priv_doc_id = uuid.uuid4()
    now = datetime.now(UTC)

    class _FakeDocRepo:
        def __init__(self, _db: Any) -> None:
            pass

        async def get_document(self, did: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            if did == priv_doc_id:
                return SimpleNamespace(
                    id=priv_doc_id,
                    workspace_id=ws_id,
                    uploaded_by=user.id,
                    visibility="private",
                )
            return None

    class _FakeResRepo:
        def __init__(self, _db: Any) -> None:
            pass

        async def get_session(self, sid: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            return SimpleNamespace(id=sid, status="completed")

        async def list_run_events_after(self, sid: uuid.UUID, *, after_seq: int = 0) -> list[Any]:
            events = [
                SimpleNamespace(
                    seq=1,
                    event_type="planning_started",
                    payload_json={"step": 1},
                    created_at=now,
                ),
                SimpleNamespace(
                    seq=2,
                    event_type="run_completed",
                    payload_json={"done": True},
                    created_at=now,
                ),
            ]
            return [e for e in events if e.seq > after_seq]

    monkeypatch.setattr("app.services.research_service.DocumentRepository", _FakeDocRepo)
    monkeypatch.setattr("app.services.research_service.ResearchRepository", _FakeResRepo)

    settings = Settings(
        env="test",
        groq_api_key=SecretStr("gsk_test_dummy_key"),
        allow_cloud_llm_with_private_docs=False,
    )
    svc = ResearchService(db_session=SimpleNamespace(), settings=settings)  # type: ignore[arg-type]

    # Private doc + groq -> 403 Forbidden
    with pytest.raises(Exception) as exc_priv:
        await svc.create_run(
            workspace_id=ws_id,
            actor=user,
            payload=CreateResearchRunRequest(
                title="Cloud Privacy Test",
                prompt="Analyze private document using Groq cloud.",
                attached_document_ids=[priv_doc_id],
                llm_provider="groq",
            ),
        )
    assert getattr(exc_priv.value, "status_code", None) == 403

    # Missing cross-workspace doc -> 404 NotFound
    with pytest.raises(Exception) as exc_miss:
        await svc.create_run(
            workspace_id=ws_id,
            actor=user,
            payload=CreateResearchRunRequest(
                title="Missing Doc Test",
                prompt="Analyze missing doc.",
                attached_document_ids=[uuid.uuid4()],
            ),
        )
    assert getattr(exc_miss.value, "status_code", None) == 404

    # SSE replay filters by after_seq and closes after terminal event
    frames = [
        frame
        async for frame in svc.stream_events(
            workspace_id=ws_id, session_id=uuid.uuid4(), after_seq=1
        )
    ]
    assert len(frames) == 1
    assert frames[0]["id"] == "2"
    assert frames[0]["event"] == "run_completed"


@pytest.mark.asyncio
async def test_layer08_runs_reports_knowledge_and_settings_routers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = uuid.uuid4()
    sess_id = uuid.uuid4()
    req_id = uuid.uuid4()
    rep_id = uuid.uuid4()
    know_id = uuid.uuid4()
    now = datetime.now(UTC)

    researcher = _make_user("researcher")
    reviewer = _make_user("reviewer")
    admin = _make_user("admin")
    workspace = Workspace(id=ws_id, name="Test WS", slug="test-ws-8", owner_id=researcher.id)
    current_actor = {"user": researcher}

    summary_obj = ResearchSessionSummary(
        session_id=sess_id,
        request_id=req_id,
        workspace_id=ws_id,
        title="Layer 08 API Verification",
        execution_mode="supervised",
        research_depth="standard",
        status="awaiting_approval",
        current_stage="awaiting_approval",
        attempt_number=1,
        self_correction_count=0,
        human_revision_count=0,
        version=2,
        created_at=now,
    )

    class _FakeResearchSvc:
        async def create_run(self, **kwargs: Any) -> ResearchSessionSummary:
            return summary_obj.model_copy(update={"status": "queued", "current_stage": "queued"})

        async def list_runs(self, **kwargs: Any) -> PaginatedRunsResponse:
            return PaginatedRunsResponse(
                items=[summary_obj], total=1, page=1, page_size=20, has_next=False
            )

        async def get_run_detail(self, **kwargs: Any) -> ResearchSessionDetail:
            return ResearchSessionDetail(
                **summary_obj.model_dump(),
                prompt="Detailed prompt",
                hitl_gate="report_approval",
            )

        async def get_timeline(self, **kwargs: Any) -> ExecutionTimelineResponse:
            return ExecutionTimelineResponse(
                session_id=sess_id, agent_executions=[], task_executions=[], run_events=[]
            )

        async def cancel_run(self, **kwargs: Any) -> ResearchSessionSummary:
            return summary_obj.model_copy(update={"status": "cancelled"})

        async def retry_run(self, **kwargs: Any) -> ResearchSessionSummary:
            return summary_obj.model_copy(update={"status": "queued", "attempt_number": 2})

        async def stream_events(self, **kwargs: Any):
            yield {"id": "1", "event": "run_completed", "data": '{"seq":1}'}

    class _FakeHITLSvc:
        _db = SimpleNamespace()

        async def submit_decision(self, **kwargs: Any) -> HITLDecisionOutcome:
            if kwargs["payload"].expected_version != 2:
                raise ConflictError("Version conflict", error_code="HITL_VERSION_CONFLICT")
            return HITLDecisionOutcome(
                session_id=sess_id,
                status="finalizing",
                current_stage="finalizing",
                version=3,
                human_revision_count=0,
                gate_type="report_approval",
                decision="approved",
                report_approval_status="approved",
                enqueued_resume=True,
            )

    class _FakeResRepo:
        def __init__(self, _db: Any) -> None:
            pass

        async def get_session(self, sid: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            return SimpleNamespace(
                id=sess_id,
                request_id=req_id,
                workspace_id=ws_id,
                status="finalizing",
                current_stage="finalizing",
                attempt_number=1,
                self_correction_count=0,
                human_revision_count=0,
                version=3,
                error_summary=None,
                created_at=now,
                started_at=now,
                completed_at=None,
            )

        async def get_request(self, rid: uuid.UUID, *, workspace_id: uuid.UUID) -> Any:
            return SimpleNamespace(
                id=req_id,
                title="Layer 08 API Verification",
                execution_mode="supervised",
                research_depth="standard",
            )

    class _FakeReportSvc:
        async def get_report(self, **kwargs: Any) -> ResearchReportResponse:
            return ResearchReportResponse(
                id=rep_id,
                session_id=sess_id,
                workspace_id=ws_id,
                report_version=1,
                title="Report",
                executive_summary="Summary",
                structured_payload={},
                markdown_content="# Report\n",
                approval_status="approved",
                version=1,
                created_at=now,
                updated_at=now,
            )

        async def export_report(self, **kwargs: Any) -> Any:
            return SimpleNamespace(
                content=b"# Report\n",
                media_type="text/markdown; charset=utf-8",
                filename="Report_v1.md",
            )

    know_entry = SimpleNamespace(
        id=know_id,
        workspace_id=ws_id,
        source_session_id=sess_id,
        topic="Architecture",
        claim_text="FastAPI delegates to HITLService.",
        confidence_score=0.95,
        status="active",
        qdrant_point_id=uuid.uuid4(),
        provenance_json={"citation_ids": ["C-001"]},
        verified_at=now,
    )

    class _FakeKnowRepo:
        def __init__(self, _db: Any) -> None:
            pass

        async def list_entries(self, **kwargs: Any) -> tuple[list[Any], int]:
            return [know_entry], 1

    class _FakeKnowSvc:
        async def update_knowledge_entry(self, **kwargs: Any) -> Any:
            know_entry.topic = kwargs.get("topic") or know_entry.topic
            return know_entry

        async def delete_knowledge_entry(self, **kwargs: Any) -> None:
            return None

    class _FakeDB:
        async def commit(self) -> None:
            return None

    monkeypatch.setattr("app.api.v1.runs.ResearchRepository", _FakeResRepo)
    monkeypatch.setattr("app.api.v1.knowledge.KnowledgeRepository", _FakeKnowRepo)

    settings = Settings(
        env="test",
        rate_limit_enabled=False,
        jwt_secret_key=SecretStr("super-secret-jwt-value-must-never-leak-12345"),
        groq_api_key=SecretStr("gsk_super_secret_value_never_leak"),
    )
    app = create_app(settings)
    app.dependency_overrides[get_current_user] = lambda: current_actor["user"]
    app.dependency_overrides[get_workspace_context] = lambda: WorkspaceContext(
        user=current_actor["user"], workspace=workspace, workspace_role="owner"
    )
    app.dependency_overrides[get_research_service] = lambda: _FakeResearchSvc()
    app.dependency_overrides[get_hitl_service] = lambda: _FakeHITLSvc()
    app.dependency_overrides[get_report_export_service] = lambda: _FakeReportSvc()
    app.dependency_overrides[get_knowledge_service] = lambda: _FakeKnowSvc()
    app.dependency_overrides[get_db_session] = lambda: _FakeDB()

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Runs CRUD + SSE + HITL decision (409 vs 200) + cancel + retry
        r_post = await client.post(
            "/api/v1/runs",
            json={
                "title": "Benchmark",
                "prompt": "Compare local Ollama and Groq pipelines.",
                "execution_mode": "supervised",
                "research_depth": "standard",
            },
        )
        assert r_post.status_code == 202
        assert (await client.get("/api/v1/runs")).status_code == 200
        assert (await client.get(f"/api/v1/runs/{sess_id}")).status_code == 200
        assert (await client.get(f"/api/v1/runs/{sess_id}/timeline")).status_code == 200

        r_sse = await client.get(f"/api/v1/runs/{sess_id}/events")
        assert r_sse.status_code == 200
        assert "run_completed" in r_sse.text

        r_conflict = await client.post(
            f"/api/v1/runs/{sess_id}/decision",
            json={
                "gate_type": "report_approval",
                "decision": "approved",
                "expected_version": 99,
            },
        )
        assert r_conflict.status_code == 409

        r_ok = await client.post(
            f"/api/v1/runs/{sess_id}/decision",
            json={
                "gate_type": "report_approval",
                "decision": "approved",
                "expected_version": 2,
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["status"] == "finalizing"
        assert (await client.post(f"/api/v1/runs/{sess_id}/cancel")).status_code == 200
        assert (await client.post(f"/api/v1/runs/{sess_id}/retry")).status_code == 202

        # 2. Reports get & download
        assert (await client.get(f"/api/v1/reports/{rep_id}")).status_code == 200
        r_dl = await client.get(f"/api/v1/reports/{rep_id}/download?format=markdown")
        assert r_dl.status_code == 200
        assert "attachment;" in r_dl.headers["content-disposition"]

        # 3. Knowledge RBAC: researcher read ok, update forbidden; reviewer update/delete ok
        assert (await client.get("/api/v1/knowledge")).status_code == 200
        assert (
            await client.patch(f"/api/v1/knowledge/{know_id}", json={"topic": "Updated"})
        ).status_code == 403

        current_actor["user"] = reviewer
        r_kpatch = await client.patch(f"/api/v1/knowledge/{know_id}", json={"topic": "Updated"})
        assert r_kpatch.status_code == 200
        assert r_kpatch.json()["topic"] == "Updated"
        assert (await client.delete(f"/api/v1/knowledge/{know_id}")).status_code == 204

        # 4. Settings: researcher sees safe summary (no admin fields, zero secrets); admin updates
        r_cfg_res = await client.get("/api/v1/settings/runtime")
        assert r_cfg_res.status_code == 200
        assert "super-secret-jwt" not in r_cfg_res.text
        assert "gsk_super_secret" not in r_cfg_res.text
        assert RuntimeConfigSummary.model_validate(r_cfg_res.json()).groq_configured is None
        assert (
            await client.patch(
                "/api/v1/settings/thresholds", json={"eval_min_overall_score": 0.85}
            )
        ).status_code == 403

        current_actor["user"] = admin
        r_cfg_admin = await client.patch(
            "/api/v1/settings/thresholds", json={"eval_min_overall_score": 0.85}
        )
        assert r_cfg_admin.status_code == 200
        parsed_admin = RuntimeConfigSummary.model_validate(r_cfg_admin.json())
        assert parsed_admin.eval_min_overall_score == 0.85
        assert parsed_admin.groq_configured is True

        # Out-of-bounds threshold -> 422
        assert (
            await client.patch(
                "/api/v1/settings/thresholds", json={"eval_min_overall_score": 0.10}
            )
        ).status_code == 422
