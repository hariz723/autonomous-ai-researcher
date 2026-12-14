"""Evaluation, report, approval audit, citation, and long-term knowledge ORM models."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    Base,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    WorkspaceScopedMixin,
)


class EvaluationResult(UUIDPrimaryKeyMixin, Base):
    """Automated QA evaluation scorecard per iteration."""

    __tablename__ = "evaluation_results"
    __table_args__ = (
        CheckConstraint("grounding_score >= 0 AND grounding_score <= 1", name="grounding_range"),
        CheckConstraint(
            "completeness_score >= 0 AND completeness_score <= 1", name="completeness_range"
        ),
        CheckConstraint(
            "consistency_score >= 0 AND consistency_score <= 1", name="consistency_range"
        ),
        CheckConstraint("overall_score >= 0 AND overall_score <= 1", name="overall_range"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    iteration_number: Mapped[int] = mapped_column(Integer, nullable=False)
    grounding_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    completeness_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    consistency_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    overall_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    fact_check_summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    revision_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ResearchReport(UUIDPrimaryKeyMixin, WorkspaceScopedMixin, TimestampMixin, Base):
    """Versioned structured research report persisted with optimistic approval lock."""

    __tablename__ = "research_reports"
    __table_args__ = (
        CheckConstraint(
            "approval_status IN ('draft', 'pending_approval', 'approved', 'rejected')",
            name="approval_status_valid",
        ),
        Index(
            "ix_research_reports_structured_payload_gin",
            "structured_payload",
            postgresql_using="gin",
        ),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    report_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    executive_summary: Mapped[str] = mapped_column(Text, nullable=False)
    structured_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    markdown_content: Mapped[str] = mapped_column(Text, nullable=False)
    approval_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="draft", server_default="draft"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class ApprovalHistory(UUIDPrimaryKeyMixin, Base):
    """Immutable audit log of HITL plan and report approval/rejection decisions."""

    __tablename__ = "approval_history"
    __table_args__ = (
        CheckConstraint(
            "gate_type IN ('plan_approval', 'report_approval')",
            name="gate_type_valid",
        ),
        CheckConstraint(
            "decision IN ('approved', 'rejected')",
            name="decision_valid",
        ),
    )

    report_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_reports.id", ondelete="CASCADE"),
        nullable=True,
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reviewer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    gate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    decision: Mapped[str] = mapped_column(String(24), nullable=False)
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class KnowledgeEntry(
    UUIDPrimaryKeyMixin,
    WorkspaceScopedMixin,
    SoftDeleteMixin,
    Base,
):
    """Verified long-term institutional knowledge synchronized with Qdrant."""

    __tablename__ = "knowledge_entries"
    __table_args__ = (
        CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 1",
            name="confidence_range",
        ),
        CheckConstraint(
            "status IN ('active', 'superseded', 'archived')",
            name="status_valid",
        ),
        Index(
            "ix_knowledge_entries_workspace_topic_active",
            "workspace_id",
            "topic",
            postgresql_where=text("status = 'active' AND deleted_at IS NULL"),
        ),
        Index(
            "ix_knowledge_entries_provenance_gin",
            "provenance_json",
            postgresql_using="gin",
        ),
    )

    source_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    topic: Mapped[str] = mapped_column(String(255), nullable=False)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_score: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="active", server_default="active"
    )
    qdrant_point_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, unique=True
    )
    provenance_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    verified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SourceCitation(UUIDPrimaryKeyMixin, Base):
    """Captured evidence snippet and citation provenance linked to a session."""

    __tablename__ = "source_citations"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('web', 'document', 'knowledge')",
            name="source_type_valid",
        ),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    citation_code: Mapped[str] = mapped_column(String(16), nullable=False)
    source_type: Mapped[str] = mapped_column(String(24), nullable=False)
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    knowledge_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("knowledge_entries.id", ondelete="SET NULL"),
        nullable=True,
    )
    external_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    location_meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
