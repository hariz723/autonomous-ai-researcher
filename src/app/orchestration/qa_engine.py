"""Deterministic QA pre-verifier and Python policy enforcement over EvaluationScorecard."""

import re
from dataclasses import dataclass, field

from app.core.config import Settings
from app.orchestration.schemas import (
    ConsolidatedEvidenceBundle,
    EvaluationIssue,
    EvaluationScorecard,
    ResearchPlan,
    SectionEvaluation,
    StructuredResearchReport,
)

_CITATION_BRACKET_RE = re.compile(r"\[(C-[A-Za-z0-9_-]+)\]")
_PLACEHOLDER_RE = re.compile(r"\b(?:todo|tbd|lorem\s+ipsum|insert\s+here|coming\s+soon)\b", re.I)
_MIN_SECTION_CHARS = 15


@dataclass(frozen=True)
class DeterministicQAResult:
    """Deterministic Python verification findings over a draft StructuredResearchReport."""

    dangling_citations: list[str] = field(default_factory=list)
    uncited_sections: list[str] = field(default_factory=list)
    incomplete_sections: list[str] = field(default_factory=list)
    missing_subquestions: list[str] = field(default_factory=list)
    issues: list[EvaluationIssue] = field(default_factory=list)

    @property
    def has_blockers(self) -> bool:
        return bool(
            self.dangling_citations or self.uncited_sections or self.incomplete_sections
        )


def compute_weighted_overall_score(
    *,
    grounding_score: float,
    completeness_score: float,
    consistency_score: float,
) -> float:
    """Compute canonical Layer 07 weighted score: 0.45*G + 0.35*C + 0.20*Consistency."""
    score = (0.45 * grounding_score) + (0.35 * completeness_score) + (0.20 * consistency_score)
    return round(max(0.0, min(1.0, score)), 4)


def run_deterministic_qa_checks(
    *,
    report: StructuredResearchReport,
    evidence_bundle: ConsolidatedEvidenceBundle | None = None,
    plan: ResearchPlan | None = None,
) -> DeterministicQAResult:
    """Run deterministic citation integrity, completeness, and sub-question coverage checks."""
    known_ids = {item.citation_id for item in report.citations}
    if evidence_bundle is not None:
        known_ids.update(item.citation_id for item in evidence_bundle.items)

    dangling_all: set[str] = set()
    uncited_sections: list[str] = []
    incomplete_sections: list[str] = []
    missing_subquestions: list[str] = []
    issues: list[EvaluationIssue] = []
    issue_seq = 0

    def _next_id() -> str:
        nonlocal issue_seq
        issue_seq += 1
        return f"DET-{issue_seq:03d}"

    # Check executive summary and methodology for dangling citations
    for field_name, content in (
        ("executive_summary", report.executive_summary),
        ("methodology", report.methodology),
    ):
        found = set(_CITATION_BRACKET_RE.findall(content))
        dangling = sorted(found - known_ids)
        if dangling:
            dangling_all.update(dangling)
            issues.append(
                EvaluationIssue(
                    issue_id=_next_id(),
                    issue_type="missing_citation",
                    severity="critical",
                    target_section_id=field_name,
                    responsible_agent="report_generator_agent",
                    claim_or_gap_excerpt=f"Dangling citation(s) in {field_name}: {dangling}",
                    actionable_feedback=(
                        f"Replace or remove unverified citation markers {dangling} in {field_name}."
                    ),
                    requires_new_evidence=False,
                )
            )

    if not report.sections:
        issues.append(
            EvaluationIssue(
                issue_id=_next_id(),
                issue_type="incomplete_section",
                severity="critical",
                target_section_id="executive_summary",
                responsible_agent="content_generator_agent",
                claim_or_gap_excerpt="Report has zero thematic sections.",
                actionable_feedback="Generate at least one cited thematic report section.",
                requires_new_evidence=False,
            )
        )

    for sec in report.sections:
        body = sec.markdown_body.strip()
        inline_cits = set(_CITATION_BRACKET_RE.findall(body))
        all_sec_cits = inline_cits | set(sec.citation_ids)
        sec_dangling = sorted(all_sec_cits - known_ids)
        if sec_dangling:
            dangling_all.update(sec_dangling)
            issues.append(
                EvaluationIssue(
                    issue_id=_next_id(),
                    issue_type="missing_citation",
                    severity="critical",
                    target_section_id=sec.section_id,
                    responsible_agent="report_generator_agent",
                    claim_or_gap_excerpt=f"Dangling citation(s) {sec_dangling}",
                    actionable_feedback=(
                        f"Remove or ground dangling citation(s) {sec_dangling} in section "
                        f"'{sec.title}'."
                    ),
                    requires_new_evidence=False,
                )
            )

        acknowledges_gap = (
            "insufficient evidence" in body.lower()
            or "no relevant evidence" in body.lower()
        )
        if not all_sec_cits and not acknowledges_gap:
            uncited_sections.append(sec.section_id)
            issues.append(
                EvaluationIssue(
                    issue_id=_next_id(),
                    issue_type="unsupported_claim",
                    severity="major",
                    target_section_id=sec.section_id,
                    responsible_agent="content_generator_agent",
                    claim_or_gap_excerpt=f"Section '{sec.title}' has no citations or gap note.",
                    actionable_feedback=(
                        f"Attach verified [C-XXX] citations to claims in '{sec.title}' "
                        "or explicitly note insufficient evidence."
                    ),
                    requires_new_evidence=True,
                    suggested_queries=[sec.title],
                )
            )

        if len(body) < _MIN_SECTION_CHARS or _PLACEHOLDER_RE.search(body):
            incomplete_sections.append(sec.section_id)
            issues.append(
                EvaluationIssue(
                    issue_id=_next_id(),
                    issue_type="incomplete_section",
                    severity="major",
                    target_section_id=sec.section_id,
                    responsible_agent="content_generator_agent",
                    claim_or_gap_excerpt=(
                        f"Section '{sec.title}' is empty or contains placeholders."
                    ),
                    actionable_feedback=(
                        f"Complete section '{sec.title}' with grounded findings and remove "
                        "placeholder text."
                    ),
                    requires_new_evidence=False,
                )
            )

    # Check required sub-question coverage when plan is provided
    if plan is not None and report.sections:
        full_report_text = " ".join(
            [report.executive_summary, *(f"{s.title} {s.markdown_body}" for s in report.sections)]
        ).lower()
        coverage = evidence_bundle.coverage_by_subquestion if evidence_bundle else {}
        for sq in plan.sub_questions:
            if not sq.required:
                continue
            has_mapped_cits = bool(coverage.get(sq.question_id))
            keywords = [tok for tok in re.findall(r"[a-z0-9]{4,}", sq.question.lower())][:4]
            keyword_hit = bool(keywords) and any(kw in full_report_text for kw in keywords)
            if not has_mapped_cits and not keyword_hit:
                missing_subquestions.append(sq.question_id)
                issues.append(
                    EvaluationIssue(
                        issue_id=_next_id(),
                        issue_type="missing_subquestion",
                        severity="major",
                        target_section_id=report.sections[0].section_id,
                        responsible_agent="rag_retrieval_agent",
                        claim_or_gap_excerpt=f"Required sub-question {sq.question_id} uncovered.",
                        actionable_feedback=(
                            f"Retrieve evidence and address required sub-question '{sq.question}'."
                        ),
                        suggested_queries=[sq.question],
                        requires_new_evidence=True,
                    )
                )

    return DeterministicQAResult(
        dangling_citations=sorted(dangling_all),
        uncited_sections=uncited_sections,
        incomplete_sections=incomplete_sections,
        missing_subquestions=missing_subquestions,
        issues=issues,
    )


def enforce_scorecard_policy(
    *,
    scorecard: EvaluationScorecard,
    det_result: DeterministicQAResult,
    settings: Settings,
    iteration_number: int,
) -> EvaluationScorecard:
    """Merge deterministic findings and enforce Python-side pass/fail threshold policy."""
    existing_keys = {(i.target_section_id, i.issue_type) for i in scorecard.issues}
    merged_issues = list(scorecard.issues)
    for det_issue in det_result.issues:
        key = (det_issue.target_section_id, det_issue.issue_type)
        if key not in existing_keys:
            merged_issues.append(det_issue)
            existing_keys.add(key)

    failing_det_sections = {
        i.target_section_id
        for i in det_result.issues
        if i.severity in ("critical", "major")
    }
    updated_sections: list[SectionEvaluation] = []
    for sec_eval in scorecard.section_evaluations:
        if sec_eval.section_id in failing_det_sections and sec_eval.passed:
            extra_ids = [
                i.issue_id
                for i in det_result.issues
                if i.target_section_id == sec_eval.section_id
            ]
            updated_sections.append(
                sec_eval.model_copy(
                    update={
                        "passed": False,
                        "issue_ids": list(dict.fromkeys([*sec_eval.issue_ids, *extra_ids])),
                    }
                )
            )
        else:
            updated_sections.append(sec_eval)

    summary = dict(scorecard.fact_check_summary)
    summary["dangling_citations"] = len(det_result.dangling_citations)
    if det_result.dangling_citations:
        summary["unverified_critical"] = max(
            summary.get("unverified_critical", 0),
            len(det_result.dangling_citations),
        )

    weighted_overall = compute_weighted_overall_score(
        grounding_score=scorecard.grounding_score,
        completeness_score=scorecard.completeness_score,
        consistency_score=scorecard.consistency_score,
    )
    effective_overall = (
        weighted_overall
        if abs(scorecard.overall_score - weighted_overall) > 0.05
        else scorecard.overall_score
    )

    contradicted = summary.get("contradicted", 0)
    unverified_critical = summary.get("unverified_critical", 0)
    below_threshold = (
        scorecard.grounding_score < settings.eval_min_grounding_score
        or scorecard.completeness_score < settings.eval_min_completeness_score
        or scorecard.consistency_score < settings.eval_min_consistency_score
        or effective_overall < settings.eval_min_overall_score
    )
    has_critical_det = any(i.severity == "critical" for i in det_result.issues)
    hard_fail = (
        contradicted > settings.eval_max_contradicted_claims
        or unverified_critical > settings.eval_max_unverified_critical
        or bool(det_result.dangling_citations)
        or has_critical_det
        or below_threshold
    )

    passed = scorecard.passed and not hard_fail
    if passed:
        recommended = "pass_to_hitl"
    elif scorecard.recommended_action == "pass_to_hitl":
        recommended = "auto_revise"
    else:
        recommended = scorecard.recommended_action

    thresholds_snapshot: dict[str, float | int] = {
        "eval_min_grounding_score": settings.eval_min_grounding_score,
        "eval_min_completeness_score": settings.eval_min_completeness_score,
        "eval_min_consistency_score": settings.eval_min_consistency_score,
        "eval_min_overall_score": settings.eval_min_overall_score,
        "eval_max_contradicted_claims": settings.eval_max_contradicted_claims,
        "eval_max_unverified_critical": settings.eval_max_unverified_critical,
    }

    return scorecard.model_copy(
        update={
            "iteration_number": iteration_number,
            "overall_score": effective_overall,
            "thresholds_applied": thresholds_snapshot,
            "fact_check_summary": summary,
            "section_evaluations": updated_sections,
            "issues": merged_issues,
            "passed": passed,
            "recommended_action": recommended,
        }
    )
