"""Repository for evaluation scorecards, versioned reports, HITL approvals, and citations."""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError
from app.db.models.quality import (
    ApprovalHistory,
    EvaluationResult,
    ResearchReport,
    SourceCitation,
)


class QualityRepository:
    """Encapsulates persistence for evaluations, reports, approvals, and citations."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save_evaluation(
        self,
        *,
        session_id: uuid.UUID,
        iteration_number: int,
        grounding_score: float,
        completeness_score: float,
        consistency_score: float,
        overall_score: float,
        passed: bool,
        fact_check_summary: dict[str, Any],
        revision_instructions: str | None = None,
    ) -> EvaluationResult:
        row = EvaluationResult(
            session_id=session_id,
            iteration_number=iteration_number,
            grounding_score=Decimal(f"{grounding_score:.3f}"),
            completeness_score=Decimal(f"{completeness_score:.3f}"),
            consistency_score=Decimal(f"{consistency_score:.3f}"),
            overall_score=Decimal(f"{overall_score:.3f}"),
            passed=passed,
            fact_check_summary=fact_check_summary,
            revision_instructions=revision_instructions,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_session_evaluations(self, session_id: uuid.UUID) -> list[EvaluationResult]:
        result = await self._session.execute(
            select(EvaluationResult)
            .where(EvaluationResult.session_id == session_id)
            .order_by(EvaluationResult.iteration_number.asc())
        )
        return list(result.scalars().all())

    async def create_report_version(
        self,
        *,
        session_id: uuid.UUID,
        workspace_id: uuid.UUID,
        title: str,
        executive_summary: str,
        structured_payload: dict[str, Any],
        markdown_content: str,
        approval_status: str = "pending_approval",
    ) -> ResearchReport:
        max_ver_res = await self._session.execute(
            select(func.coalesce(func.max(ResearchReport.report_version), 0)).where(
                ResearchReport.session_id == session_id
            )
        )
        next_ver = int(max_ver_res.scalar_one()) + 1
        row = ResearchReport(
            session_id=session_id,
            workspace_id=workspace_id,
            report_version=next_ver,
            title=title,
            executive_summary=executive_summary,
            structured_payload=structured_payload,
            markdown_content=markdown_content,
            approval_status=approval_status,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def get_report(
        self, report_id: uuid.UUID, *, workspace_id: uuid.UUID
    ) -> ResearchReport | None:
        result = await self._session.execute(
            select(ResearchReport).where(
                ResearchReport.id == report_id,
                ResearchReport.workspace_id == workspace_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_latest_session_report(
        self, session_id: uuid.UUID, *, workspace_id: uuid.UUID
    ) -> ResearchReport | None:
        result = await self._session.execute(
            select(ResearchReport)
            .where(
                ResearchReport.session_id == session_id,
                ResearchReport.workspace_id == workspace_id,
            )
            .order_by(ResearchReport.report_version.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def update_report_approval_optimistic(
        self,
        report_id: uuid.UUID,
        *,
        workspace_id: uuid.UUID,
        expected_version: int,
        approval_status: str,
    ) -> ResearchReport:
        result = await self._session.execute(
            update(ResearchReport)
            .where(
                ResearchReport.id == report_id,
                ResearchReport.workspace_id == workspace_id,
                ResearchReport.version == expected_version,
            )
            .values(
                approval_status=approval_status,
                version=ResearchReport.version + 1,
            )
            .returning(ResearchReport)
        )
        updated = result.scalar_one_or_none()
        if updated is None:
            raise ConflictError(
                f"Report {report_id} approval conflicted at version {expected_version}."
            )
        return updated

    async def record_approval_decision(
        self,
        *,
        session_id: uuid.UUID,
        reviewer_id: uuid.UUID,
        gate_type: str,
        decision: str,
        report_id: uuid.UUID | None = None,
        feedback: str | None = None,
    ) -> ApprovalHistory:
        row = ApprovalHistory(
            report_id=report_id,
            session_id=session_id,
            reviewer_id=reviewer_id,
            gate_type=gate_type,
            decision=decision,
            feedback=feedback,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def list_approval_history(self, session_id: uuid.UUID) -> list[ApprovalHistory]:
        result = await self._session.execute(
            select(ApprovalHistory)
            .where(ApprovalHistory.session_id == session_id)
            .order_by(ApprovalHistory.decided_at.asc())
        )
        return list(result.scalars().all())

    async def add_citations(
        self,
        *,
        session_id: uuid.UUID,
        citations: list[dict[str, Any]],
    ) -> list[SourceCitation]:
        rows: list[SourceCitation] = []
        for item in citations:
            row = SourceCitation(
                session_id=session_id,
                citation_code=item["citation_code"],
                source_type=item["source_type"],
                document_id=item.get("document_id"),
                knowledge_id=item.get("knowledge_id"),
                external_url=item.get("external_url"),
                title=item["title"],
                excerpt=item["excerpt"],
                location_meta=item.get("location_meta") or {},
            )
            self._session.add(row)
            rows.append(row)
        await self._session.flush()
        return rows

    async def list_session_citations(self, session_id: uuid.UUID) -> list[SourceCitation]:
        result = await self._session.execute(
            select(SourceCitation)
            .where(SourceCitation.session_id == session_id)
            .order_by(SourceCitation.citation_code.asc())
        )
        return list(result.scalars().all())
