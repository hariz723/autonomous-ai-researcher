"""Crew builders (Planning, Research, Analysis, Knowledge, Quality Assurance) and guardrails."""

import re
from collections.abc import Callable
from typing import Any

from crewai import Crew, Process, Task, TaskOutput
from pydantic import BaseModel, Field

from app.core.config import Settings
from app.orchestration.agents import AgentSuite
from app.orchestration.schemas import (
    AnalysisSynthesis,
    CandidateKnowledgeClaim,
    ConsolidatedEvidenceBundle,
    DocumentAnalysisFindings,
    EvaluationScorecard,
    EvidenceItem,
    ExternalEvidenceSet,
    FactCheckReport,
    KnowledgeReconciliationResult,
    PartialSectionPatch,
    QuantitativeAnalysisReport,
    RAGRetrievalBundle,
    ResearchPlan,
    StructuredResearchReport,
    SynthesizedContentPackage,
    TechnicalAnalysisReport,
)

_CITATION_PATTERN = re.compile(r"\[C-\d{1,5}\]")


def validate_citation_markers(result: TaskOutput) -> tuple[bool, Any]:
    """Ensure synthesized sections include citation tags or explicit gap acknowledgements."""
    pydantic_obj = getattr(result, "pydantic", None)
    if not isinstance(pydantic_obj, SynthesizedContentPackage):
        return (False, "Output must conform to SynthesizedContentPackage.")
    if not pydantic_obj.sections:
        return (False, "At least one report section must be generated.")

    missing_sections: list[str] = []
    for section in pydantic_obj.sections:
        has_inline_tag = bool(_CITATION_PATTERN.search(section.markdown_body))
        has_citation_ids = bool(section.citation_ids)
        acknowledges_gap = "insufficient evidence" in section.markdown_body.lower()
        if not (has_inline_tag or has_citation_ids or acknowledges_gap):
            missing_sections.append(section.section_id)

    if missing_sections:
        return (
            False,
            "Sections missing citation references or explicit evidence-gap notes: "
            + ", ".join(missing_sections),
        )
    return (True, pydantic_obj)


def make_qa_consistency_guardrail(
    settings: Settings,
) -> Callable[[TaskOutput], tuple[bool, Any]]:
    """Enforce Python-level QA thresholds so Reviewer Agent cannot bypass failing checks."""

    def validate_qa_consistency(result: TaskOutput) -> tuple[bool, Any]:
        scorecard = getattr(result, "pydantic", None)
        if not isinstance(scorecard, EvaluationScorecard):
            return (False, "Output must conform to EvaluationScorecard.")

        contradicted = scorecard.fact_check_summary.get("contradicted", 0)
        unverified_critical = scorecard.fact_check_summary.get("unverified_critical", 0)
        below_threshold = (
            scorecard.grounding_score < settings.eval_min_grounding_score
            or scorecard.completeness_score < settings.eval_min_completeness_score
            or scorecard.consistency_score < settings.eval_min_consistency_score
            or scorecard.overall_score < settings.eval_min_overall_score
        )
        if scorecard.passed and (
            contradicted > settings.eval_max_contradicted_claims
            or unverified_critical > settings.eval_max_unverified_critical
            or below_threshold
        ):
            return (
                False,
                "Cannot mark passed=True when contradicted/unverified_critical exceed limits "
                "or any score is below configured quality thresholds.",
            )
        return (True, scorecard)

    return validate_qa_consistency


def build_planning_crew(
    agents: AgentSuite,
    *,
    max_rpm: int = 20,
    step_callback: Any = None,
    task_callback: Any = None,
    verbose: bool = False,
) -> Crew:
    """Build single-task Crew for Planner Agent to produce ResearchPlan."""
    plan_task = Task(
        description=(
            "Analyze the research prompt: {prompt}\n"
            "Attached documents: {attached_document_ids}\n"
            "Revision instructions (if re-planning): {revision_instructions}\n"
            "Inspect available document manifests and prior verified knowledge, then create a "
            "structured ResearchPlan with ordered sub-questions and target tracks."
        ),
        expected_output="Valid ResearchPlan JSON matching the Pydantic schema.",
        agent=agents.planner,
        output_pydantic=ResearchPlan,
    )
    return Crew(
        agents=[agents.planner],
        tasks=[plan_task],
        process=Process.sequential,
        max_rpm=max_rpm,
        step_callback=step_callback,
        task_callback=task_callback,
        verbose=verbose,
    )


def build_research_crew(
    agents: AgentSuite,
    *,
    depth: str = "standard",
    max_rpm: int = 20,
    step_callback: Any = None,
    task_callback: Any = None,
    verbose: bool = False,
) -> Crew:
    """Build Research Crew supporting parallel async tracks or hierarchical deep mode."""
    web_task = Task(
        description=(
            "Execute web, arXiv, and Wikipedia research for plan: {plan_json}\n"
            "Focus on sub-questions requiring external sources. "
            "Revision hints: {revision_instructions}"
        ),
        expected_output="ExternalEvidenceSet containing retrieved sources and any gaps.",
        agent=agents.web_search,
        async_execution=(depth != "deep"),
        output_pydantic=ExternalEvidenceSet,
    )
    doc_task = Task(
        description=(
            "Analyze uploaded documents ({attached_document_ids}) for plan: {plan_json}\n"
            "Extract structural definitions, tables, and page-referenced findings."
        ),
        expected_output="DocumentAnalysisFindings with page/section evidence items.",
        agent=agents.doc_analysis,
        async_execution=(depth != "deep"),
        output_pydantic=DocumentAnalysisFindings,
    )
    rag_task = Task(
        description=(
            "Query Qdrant document chunks and verified workspace knowledge for plan: {plan_json}\n"
            "Return high-precision semantic chunks with exact citation provenance."
        ),
        expected_output="RAGRetrievalBundle containing deduplicated semantic passages.",
        agent=agents.rag_retrieval,
        async_execution=(depth != "deep"),
        output_pydantic=RAGRetrievalBundle,
    )
    consolidate_task = Task(
        description=(
            "Consolidate all findings from external web search, document analysis, and RAG "
            "retrieval into a unified ConsolidatedEvidenceBundle mapped to sub-questions."
        ),
        expected_output="ConsolidatedEvidenceBundle with citation IDs and identified gaps.",
        agent=agents.research_lead,
        context=[web_task, doc_task, rag_task],
        async_execution=False,
        output_pydantic=ConsolidatedEvidenceBundle,
    )

    if depth == "deep":
        return Crew(
            agents=[agents.web_search, agents.doc_analysis, agents.rag_retrieval],
            tasks=[web_task, doc_task, rag_task, consolidate_task],
            process=Process.hierarchical,
            manager_agent=agents.research_lead,
            max_rpm=max_rpm,
            step_callback=step_callback,
            task_callback=task_callback,
            verbose=verbose,
        )

    return Crew(
        agents=[agents.web_search, agents.doc_analysis, agents.rag_retrieval, agents.research_lead],
        tasks=[web_task, doc_task, rag_task, consolidate_task],
        process=Process.sequential,
        max_rpm=max_rpm,
        step_callback=step_callback,
        task_callback=task_callback,
        verbose=verbose,
    )


def build_analysis_crew(
    agents: AgentSuite,
    *,
    max_rpm: int = 20,
    step_callback: Any = None,
    task_callback: Any = None,
    verbose: bool = False,
) -> Crew:
    """Build Analysis Crew running Technical and Data Analysts in parallel before merging."""
    tech_task = Task(
        description=(
            "Perform deep technical and architectural analysis over evidence: {evidence_json}\n"
            "Identify mechanisms, trade-offs, feasibility, and technical gaps."
        ),
        expected_output="TechnicalAnalysisReport grounded in cited evidence.",
        agent=agents.technical_analyst,
        async_execution=True,
        output_pydantic=TechnicalAnalysisReport,
    )
    data_task = Task(
        description=(
            "Perform quantitative and comparative analysis over evidence: {evidence_json}\n"
            "Use safe_calculator for all arithmetic and flag conflicting numbers."
        ),
        expected_output="QuantitativeAnalysisReport with comparisons and conflicts.",
        agent=agents.data_analyst,
        async_execution=True,
        output_pydantic=QuantitativeAnalysisReport,
    )
    merge_task = Task(
        description="Merge technical and quantitative analysis reports into AnalysisSynthesis.",
        expected_output="Unified AnalysisSynthesis Pydantic payload.",
        agent=agents.technical_analyst,
        context=[tech_task, data_task],
        async_execution=False,
        output_pydantic=AnalysisSynthesis,
    )
    return Crew(
        agents=[agents.technical_analyst, agents.data_analyst],
        tasks=[tech_task, data_task, merge_task],
        process=Process.sequential,
        max_rpm=max_rpm,
        step_callback=step_callback,
        task_callback=task_callback,
        verbose=verbose,
    )


def build_knowledge_crew(
    agents: AgentSuite,
    *,
    max_rpm: int = 20,
    step_callback: Any = None,
    task_callback: Any = None,
    verbose: bool = False,
) -> Crew:
    """Build Knowledge Crew for memory reconciliation, content synthesis, and report assembly."""
    reconcile_task = Task(
        description=(
            "Cross-check synthesized evidence ({evidence_json}) and analysis ({analysis_json}) "
            "against Qdrant long-term workspace knowledge to flag novel vs. superseded facts."
        ),
        expected_output="KnowledgeReconciliationResult.",
        agent=agents.rag_retrieval,
        output_pydantic=KnowledgeReconciliationResult,
    )
    synthesize_task = Task(
        description=(
            "Draft thematic report sections for prompt '{prompt}' using plan {plan_json}, "
            "evidence {evidence_json}, and analysis {analysis_json}. Attach [C-XXX] citations "
            "to every factual claim and extract CandidateKnowledgeClaim entries. "
            "Locked sections (preserve unchanged if revising): {locked_sections}. "
            "Targeted revision feedback: {revision_instructions}."
        ),
        expected_output="SynthesizedContentPackage with cited sections and candidate claims.",
        agent=agents.content_generator,
        context=[reconcile_task],
        output_pydantic=SynthesizedContentPackage,
        guardrail=validate_citation_markers,
    )
    report_task = Task(
        description=(
            "Compile StructuredResearchReport from the synthesized sections, evidence citations, "
            "executive summary, methodology, and explicit limitations."
        ),
        expected_output="Complete StructuredResearchReport JSON.",
        agent=agents.report_generator,
        context=[synthesize_task, reconcile_task],
        output_pydantic=StructuredResearchReport,
    )
    return Crew(
        agents=[agents.rag_retrieval, agents.content_generator, agents.report_generator],
        tasks=[reconcile_task, synthesize_task, report_task],
        process=Process.sequential,
        max_rpm=max_rpm,
        step_callback=step_callback,
        task_callback=task_callback,
        verbose=verbose,
    )


def build_qa_crew(
    agents: AgentSuite,
    *,
    settings: Settings,
    max_rpm: int = 20,
    step_callback: Any = None,
    task_callback: Any = None,
    verbose: bool = False,
) -> Crew:
    """Build Quality Assurance Crew with Fact Checker and Reviewer (controlled delegation)."""
    fact_check_task = Task(
        description=(
            "Audit every claim and citation in draft report {draft_report_json} against "
            "collected evidence {evidence_json}. Classify each claim as verified, "
            "partially_supported, contradicted, or unverified."
        ),
        expected_output="FactCheckReport with explicit verdict counts.",
        agent=agents.fact_checker,
        output_pydantic=FactCheckReport,
    )
    review_task = Task(
        description=(
            "Evaluate draft report {draft_report_json} and FactCheckReport against "
            "ResearchPlan {plan_json} and quality thresholds (grounding>={min_grounding}, "
            "completeness>={min_completeness}, consistency>={min_consistency}, "
            "overall>={min_overall}). Output EvaluationScorecard with exact target_section_id "
            "and responsible_agent for any failing issues."
        ),
        expected_output="EvaluationScorecard Pydantic object.",
        agent=agents.reviewer,
        context=[fact_check_task],
        output_pydantic=EvaluationScorecard,
        guardrail=make_qa_consistency_guardrail(settings),
    )
    return Crew(
        agents=[agents.fact_checker, agents.reviewer],
        tasks=[fact_check_task, review_task],
        process=Process.sequential,
        max_rpm=max_rpm,
        step_callback=step_callback,
        task_callback=task_callback,
        verbose=verbose,
    )


class TargetedEvidenceOutput(BaseModel):
    """Structured evidence output returned by a targeted specialist revision task."""

    items: list[EvidenceItem] = Field(default_factory=list)


class PartialRegenerationPackage(BaseModel):
    """Partial section patches returned during targeted self-correction."""

    patches: list[PartialSectionPatch] = Field(default_factory=list)
    updated_executive_summary: str | None = None
    new_candidate_claims: list[CandidateKnowledgeClaim] = Field(default_factory=list)


def build_targeted_evidence_crew(
    agents: AgentSuite,
    *,
    target_agent_role: str,
    max_rpm: int = 20,
    step_callback: Any = None,
    task_callback: Any = None,
    verbose: bool = False,
) -> Crew:
    """Build a single-agent crew for targeted follow-up evidence collection."""
    role_map = {
        "web_search_agent": agents.web_search,
        "document_analysis_agent": agents.doc_analysis,
        "rag_retrieval_agent": agents.rag_retrieval,
    }
    chosen_agent = role_map.get(target_agent_role, agents.rag_retrieval)
    task = Task(
        description=(
            "Gather targeted evidence ONLY for these evaluation issues: {issues_json}\n"
            "Use suggested queries: {suggested_queries}. "
            "Existing attached documents: {attached_document_ids}. "
            "Assign fresh unique [C-XXX] citation codes."
        ),
        expected_output="TargetedEvidenceOutput JSON with grounded EvidenceItem entries.",
        agent=chosen_agent,
        output_pydantic=TargetedEvidenceOutput,
    )
    return Crew(
        agents=[chosen_agent],
        tasks=[task],
        process=Process.sequential,
        max_rpm=max_rpm,
        step_callback=step_callback,
        task_callback=task_callback,
        verbose=verbose,
    )


def build_targeted_analysis_crew(
    agents: AgentSuite,
    *,
    max_rpm: int = 20,
    step_callback: Any = None,
    task_callback: Any = None,
    verbose: bool = False,
) -> Crew:
    """Build targeted re-analysis crew over updated evidence and specific QA issues."""
    task = Task(
        description=(
            "Re-analyze ONLY the flagged analytical/quantitative issues: {issues_json}\n"
            "Evidence bundle: {evidence_json}."
        ),
        expected_output="Updated AnalysisSynthesis JSON resolving flagged discrepancies.",
        agent=agents.technical_analyst,
        output_pydantic=AnalysisSynthesis,
    )
    return Crew(
        agents=[agents.technical_analyst, agents.data_analyst],
        tasks=[task],
        process=Process.sequential,
        max_rpm=max_rpm,
        step_callback=step_callback,
        task_callback=task_callback,
        verbose=verbose,
    )


def build_partial_regeneration_crew(
    agents: AgentSuite,
    *,
    max_rpm: int = 20,
    step_callback: Any = None,
    task_callback: Any = None,
    verbose: bool = False,
) -> Crew:
    """Build targeted regeneration crew producing PartialSectionPatch ONLY for failing sections."""
    patch_task = Task(
        description=(
            "Regenerate ONLY the failing sections listed in {failing_sections_json} to resolve "
            "these issues: {issues_json}\n"
            "STRICT RULE: Do NOT modify locked sections ({locked_sections}). "
            "Ground every claim with [C-XXX] tags from evidence: {evidence_json} and "
            "analysis: {analysis_json}."
        ),
        expected_output="PartialRegenerationPackage containing PartialSectionPatch items.",
        agent=agents.content_generator,
        output_pydantic=PartialRegenerationPackage,
    )
    return Crew(
        agents=[agents.content_generator],
        tasks=[patch_task],
        process=Process.sequential,
        max_rpm=max_rpm,
        step_callback=step_callback,
        task_callback=task_callback,
        verbose=verbose,
    )
