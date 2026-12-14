"""Factory builders for all 11 specialized CrewAI agents."""

from dataclasses import dataclass

from crewai import Agent

from app.orchestration.llm_registry import LLMModelRegistry, ProviderRequest
from app.orchestration.tool_interfaces import AgentToolset


@dataclass(frozen=True)
class AgentSuite:
    """All 11 specialized agents coordinated by the 4 Crews and Master Flow."""

    planner: Agent
    research_lead: Agent
    web_search: Agent
    doc_analysis: Agent
    rag_retrieval: Agent
    technical_analyst: Agent
    data_analyst: Agent
    fact_checker: Agent
    content_generator: Agent
    reviewer: Agent
    report_generator: Agent


def build_agent_suite(
    *,
    registry: LLMModelRegistry,
    toolset: AgentToolset,
    requested_provider: ProviderRequest = "default",
    has_private_docs: bool = False,
    hierarchical_research: bool = False,
    verbose: bool = False,
) -> AgentSuite:
    """Instantiate all 11 specialized agents with least-privilege tools and hard limits."""

    def llm_for(role: str, temperature: float = 0.2) -> object:
        return registry.build_llm(
            role,  # type: ignore[arg-type]
            requested_provider=requested_provider,
            has_private_docs=has_private_docs,
            temperature=temperature,
        )

    planner = Agent(
        role="Lead Research Strategist",
        goal=(
            "Decompose complex user research requests into an actionable, prioritized, "
            "multi-source ResearchPlan tailored to attached documents and prior knowledge."
        ),
        backstory=(
            "A principal research architect skilled at turning ambiguous questions into "
            "structured investigative hypotheses and assigning specialized research tracks."
        ),
        tools=[toolset.doc_manifest, toolset.knowledge_search],
        llm=llm_for("planner", temperature=0.1),
        allow_delegation=False,
        max_iter=8,
        max_retry_limit=2,
        max_execution_time=120,
        verbose=verbose,
    )

    research_lead = Agent(
        role="Principal Research Coordinator",
        goal=(
            "Direct parallel investigative tracks, eliminate duplicate inquiries, resolve "
            "evidence gaps, and consolidate raw findings into a traceable evidence dossier."
        ),
        backstory=(
            "A veteran investigative editor who orchestrates specialist researchers, verifies "
            "coverage against the plan, and maps every snippet to sub-questions."
        ),
        tools=[],
        llm=llm_for("research_lead", temperature=0.1),
        allow_delegation=hierarchical_research,
        max_iter=12,
        max_retry_limit=2,
        max_execution_time=240,
        verbose=verbose,
    )

    web_search = Agent(
        role="External Intelligence Researcher",
        goal=(
            "Discover authoritative external sources and extract verifiable excerpts with "
            "exact URLs and retrieval context without inventing facts."
        ),
        backstory=(
            "A meticulous OSINT and academic search specialist experienced in formulating "
            "precise queries, filtering low-quality noise, and extracting primary sources."
        ),
        tools=[toolset.web_search, toolset.web_fetch],
        llm=llm_for("web_search", temperature=0.1),
        allow_delegation=False,
        max_iter=12,
        max_retry_limit=3,
        max_execution_time=180,
        verbose=verbose,
    )

    doc_analysis = Agent(
        role="Document Structure & Deep Reading Analyst",
        goal=(
            "Inspect structure, sections, tables, and key passages of user-uploaded documents "
            "so no critical context is missed by chunk-only similarity search."
        ),
        backstory=(
            "An expert technical reader accustomed to parsing long PDFs, specifications, and "
            "reports to extract structural definitions and exact page citations."
        ),
        tools=[toolset.doc_manifest, toolset.doc_reader],
        llm=llm_for("doc_analysis", temperature=0.1),
        allow_delegation=False,
        max_iter=10,
        max_retry_limit=2,
        max_execution_time=180,
        verbose=verbose,
    )

    rag_retrieval = Agent(
        role="Semantic Retrieval & Memory Specialist",
        goal=(
            "Retrieve high-precision semantic evidence from Qdrant document chunks and "
            "verified long-term workspace knowledge with strict source provenance."
        ),
        backstory=(
            "An information retrieval engineer specialized in query expansion, metadata "
            "filtering, and reconciling new evidence against institutional knowledge."
        ),
        tools=[toolset.doc_rag, toolset.knowledge_search],
        llm=llm_for("rag_retrieval", temperature=0.1),
        allow_delegation=False,
        max_iter=10,
        max_retry_limit=2,
        max_execution_time=120,
        verbose=verbose,
    )

    technical_analyst = Agent(
        role="Senior Systems & Technical Analyst",
        goal=(
            "Evaluate technical architectures, protocols, feasibility, and engineering "
            "trade-offs strictly grounded in collected evidence."
        ),
        backstory=(
            "A principal systems engineer who cuts through hype to identify concrete "
            "capabilities, failure modes, dependencies, and architectural trade-offs."
        ),
        tools=[toolset.evidence_lookup, toolset.doc_rag],
        llm=llm_for("technical_analyst", temperature=0.1),
        allow_delegation=False,
        max_iter=10,
        max_retry_limit=2,
        max_execution_time=180,
        verbose=verbose,
    )

    data_analyst = Agent(
        role="Quantitative & Comparative Data Analyst",
        goal=(
            "Extract, normalize, compare, and sanity-check quantitative metrics, timelines, "
            "and empirical evidence using deterministic calculation tools."
        ),
        backstory=(
            "A rigorous quantitative analyst skilled at spotting unit mismatches, conflicting "
            "statistics, and benchmark inconsistencies across heterogeneous sources."
        ),
        tools=[toolset.evidence_lookup, toolset.calculator],
        llm=llm_for("data_analyst", temperature=0.0),
        allow_delegation=False,
        max_iter=10,
        max_retry_limit=2,
        max_execution_time=180,
        verbose=verbose,
    )

    fact_checker = Agent(
        role="Verification & Citation Auditor",
        goal=(
            "Verify every factual claim, statistic, and quote in draft outputs against "
            "retrieved primary evidence and flag unsupported assertions or contradictions."
        ),
        backstory=(
            "An uncompromising investigative fact-checker who traces every assertion back to "
            "a concrete document chunk, knowledge ID, or external source excerpt."
        ),
        tools=[toolset.citation_verify, toolset.evidence_lookup, toolset.doc_rag],
        llm=llm_for("fact_checker", temperature=0.0),
        allow_delegation=False,
        max_iter=12,
        max_retry_limit=2,
        max_execution_time=240,
        verbose=verbose,
    )

    content_generator = Agent(
        role="Knowledge & Synthesis Writer",
        goal=(
            "Transform verified research evidence and analyses into structured thematic "
            "sections with inline [C-XXX] citations and atomic candidate knowledge claims."
        ),
        backstory=(
            "A senior research editor who distills dense multi-source intelligence into crisp "
            "prose while preserving strict citation markers and uncertainty caveats."
        ),
        tools=[toolset.evidence_lookup],
        llm=llm_for("content_generator", temperature=0.2),
        allow_delegation=False,
        max_iter=10,
        max_retry_limit=2,
        max_execution_time=240,
        verbose=verbose,
    )

    reviewer = Agent(
        role="Quality Assurance Lead & Critic",
        goal=(
            "Evaluate synthesized reports and fact-check audits against the ResearchPlan and "
            "quality thresholds, issuing an actionable pass/revise EvaluationScorecard."
        ),
        backstory=(
            "A demanding peer-review chair who enforces completeness, logical coherence, "
            "citation integrity, and readiness for human executive review."
        ),
        tools=[toolset.citation_verify, toolset.evidence_lookup],
        llm=llm_for("reviewer", temperature=0.0),
        allow_delegation=True,
        max_iter=8,
        max_retry_limit=2,
        max_execution_time=180,
        verbose=verbose,
    )

    report_generator = Agent(
        role="Structured Report Architect",
        goal=(
            "Assemble the publication-grade StructuredResearchReport with executive summary, "
            "methodology, thematic findings, citation registry, and explicit limitations."
        ),
        backstory=(
            "An executive intelligence publisher focused on structural clarity, strict Pydantic "
            "schema compliance, clean Markdown formatting, and citation traceability."
        ),
        tools=[],
        llm=llm_for("report_generator", temperature=0.1),
        allow_delegation=False,
        max_iter=8,
        max_retry_limit=2,
        max_execution_time=180,
        verbose=verbose,
    )

    return AgentSuite(
        planner=planner,
        research_lead=research_lead,
        web_search=web_search,
        doc_analysis=doc_analysis,
        rag_retrieval=rag_retrieval,
        technical_analyst=technical_analyst,
        data_analyst=data_analyst,
        fact_checker=fact_checker,
        content_generator=content_generator,
        reviewer=reviewer,
        report_generator=report_generator,
    )
