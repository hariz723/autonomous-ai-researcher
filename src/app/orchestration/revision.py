"""Targeted issue routing, evidence merging, and partial section patch application."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.orchestration.schemas import (
    ConsolidatedEvidenceBundle,
    EvaluationIssue,
    EvaluationScorecard,
    EvidenceItem,
    PartialSectionPatch,
    ReportSection,
    ResponsibleAgentRole,
    StructuredResearchReport,
)

_EVIDENCE_AGENTS: frozenset[ResponsibleAgentRole] = frozenset(
    {
        "web_search_agent",
        "document_analysis_agent",
        "rag_retrieval_agent",
    }
)
_ANALYSIS_AGENTS: frozenset[ResponsibleAgentRole] = frozenset(
    {
        "technical_analyst_agent",
        "data_analyst_agent",
    }
)


@dataclass(frozen=True)
class RevisionTriagePlan:
    """Routes QA or HITL issues to only affected sections and specialist agents."""

    locked_section_ids: list[str] = field(default_factory=list)
    failing_section_ids: list[str] = field(default_factory=list)
    evidence_issues_by_agent: dict[ResponsibleAgentRole, list[EvaluationIssue]] = field(
        default_factory=dict
    )
    analysis_issues: list[EvaluationIssue] = field(default_factory=list)
    writing_issues: list[EvaluationIssue] = field(default_factory=list)


def triage_revision_issues(
    *,
    scorecard: EvaluationScorecard | None,
    report: StructuredResearchReport | None,
    extra_issues: Sequence[EvaluationIssue] = (),
) -> RevisionTriagePlan:
    """Partition report sections into locked vs failing and route issues by agent role."""
    issues: list[EvaluationIssue] = list(extra_issues)
    if scorecard is not None:
        existing_ids = {i.issue_id for i in issues}
        for issue in scorecard.issues:
            if issue.issue_id not in existing_ids:
                issues.append(issue)

    issue_sections = {i.target_section_id for i in issues}
    locked_ids: list[str] = []
    failing_ids: list[str] = []

    if report is not None:
        eval_map = (
            {se.section_id: se.passed for se in scorecard.section_evaluations}
            if scorecard is not None
            else {}
        )
        for sec in report.sections:
            sec_passed = eval_map.get(sec.section_id, True)
            if sec_passed and sec.section_id not in issue_sections:
                locked_ids.append(sec.section_id)
            else:
                failing_ids.append(sec.section_id)
    else:
        failing_ids = sorted(issue_sections)

    evidence_by_agent: dict[ResponsibleAgentRole, list[EvaluationIssue]] = defaultdict(list)
    analysis_issues: list[EvaluationIssue] = []
    writing_issues: list[EvaluationIssue] = []

    for issue in issues:
        if issue.requires_new_evidence and issue.responsible_agent in _EVIDENCE_AGENTS:
            evidence_by_agent[issue.responsible_agent].append(issue)
        elif issue.requires_new_evidence and issue.responsible_agent not in _ANALYSIS_AGENTS:
            # Default evidence-needing defects to RAG retrieval if agent isn't an evidence track
            evidence_by_agent["rag_retrieval_agent"].append(issue)
        elif issue.responsible_agent in _ANALYSIS_AGENTS:
            analysis_issues.append(issue)
        else:
            writing_issues.append(issue)

    return RevisionTriagePlan(
        locked_section_ids=locked_ids,
        failing_section_ids=failing_ids,
        evidence_issues_by_agent=dict(evidence_by_agent),
        analysis_issues=analysis_issues,
        writing_issues=writing_issues,
    )


def build_human_feedback_issues(
    *,
    feedback: str,
    report: StructuredResearchReport | None,
    target_section_id: str | None = None,
) -> list[EvaluationIssue]:
    """Convert human reviewer rejection feedback into targeted critical EvaluationIssues."""
    clean_feedback = feedback.strip() or "Address reviewer feedback and improve grounding."
    if target_section_id:
        targets = [target_section_id]
    elif report is not None and report.sections:
        lower_fb = clean_feedback.lower()
        matched = [
            sec.section_id
            for sec in report.sections
            if sec.section_id.lower() in lower_fb or sec.title.lower() in lower_fb
        ]
        targets = matched or [sec.section_id for sec in report.sections]
    else:
        targets = ["sec_1"]

    return [
        EvaluationIssue(
            issue_id=f"HITL-{idx:03d}",
            issue_type="incomplete_section",
            severity="critical",
            target_section_id=sec_id,
            responsible_agent="content_generator_agent",
            claim_or_gap_excerpt=f"Reviewer requested revision on {sec_id}",
            actionable_feedback=clean_feedback,
            requires_new_evidence=True,
            suggested_queries=[clean_feedback[:120]],
        )
        for idx, sec_id in enumerate(targets, start=1)
    ]


def merge_evidence_items(
    existing_bundle: ConsolidatedEvidenceBundle | None,
    new_items: Sequence[EvidenceItem],
) -> ConsolidatedEvidenceBundle:
    """Append deduplicated newly gathered EvidenceItems while preserving existing citations."""
    base = existing_bundle or ConsolidatedEvidenceBundle()
    merged_items = list(base.items)
    seen_ids = {item.citation_id for item in merged_items}
    seen_fingerprints = {(item.source_ref, item.excerpt[:120]) for item in merged_items}

    for item in new_items:
        fp = (item.source_ref, item.excerpt[:120])
        if item.citation_id in seen_ids or fp in seen_fingerprints:
            continue
        merged_items.append(item)
        seen_ids.add(item.citation_id)
        seen_fingerprints.add(fp)

    return base.model_copy(update={"items": merged_items})


def merge_partial_patches(
    *,
    report: StructuredResearchReport,
    patches: Sequence[PartialSectionPatch],
    locked_section_ids: Sequence[str] = (),
    new_evidence_items: Sequence[EvidenceItem] = (),
    updated_executive_summary: str | None = None,
) -> StructuredResearchReport:
    """Deterministically apply PartialSectionPatch updates without altering locked sections."""
    locked_set = set(locked_section_ids)
    patch_map = {
        patch.section_id: patch
        for patch in patches
        if patch.section_id not in locked_set
    }

    updated_sections: list[ReportSection] = []
    for sec in report.sections:
        patch = patch_map.get(sec.section_id)
        if patch is None:
            updated_sections.append(sec)
        else:
            updated_sections.append(
                ReportSection(
                    section_id=sec.section_id,
                    title=patch.updated_title or sec.title,
                    markdown_body=patch.updated_markdown_body,
                    citation_ids=list(patch.updated_citation_ids),
                )
            )

    merged_citations = list(report.citations)
    known_cit_ids = {c.citation_id for c in merged_citations}
    for item in new_evidence_items:
        if item.citation_id not in known_cit_ids:
            merged_citations.append(item)
            known_cit_ids.add(item.citation_id)

    return report.model_copy(
        update={
            "executive_summary": (
                updated_executive_summary
                if updated_executive_summary
                else report.executive_summary
            ),
            "sections": updated_sections,
            "citations": merged_citations,
        }
    )


def is_revision_stagnated(
    *,
    score_history: Sequence[float],
    previous_issue_keys: Sequence[str],
    latest: EvaluationScorecard,
) -> bool:
    """Stop auto-revision early if score gain < 0.02 and critical/major issues recur."""
    if len(score_history) < 2:
        return False
    prev_score = score_history[-2]
    delta = latest.overall_score - prev_score
    current_issue_keys = {
        f"{issue.target_section_id}:{issue.issue_type}"
        for issue in latest.issues
        if issue.severity in ("critical", "major")
    }
    has_recurring = bool(current_issue_keys & set(previous_issue_keys))
    return delta < 0.02 and has_recurring
