export type UserRole = 'researcher' | 'reviewer' | 'admin';
export type DocumentVisibility = 'workspace' | 'private';
export type DocumentStatus = 'uploaded' | 'processing' | 'indexed' | 'failed';
export type ExecutionMode = 'autonomous' | 'supervised';
export type ResearchDepth = 'standard' | 'deep';
export type LLMProviderOverride = 'default' | 'ollama' | 'groq';
export type ReportExportFormat = 'markdown' | 'json' | 'pdf' | 'docx';
export type KnowledgeStatus = 'active' | 'superseded' | 'archived';

export interface ProblemDetail {
  type: string;
  title: string;
  status: number;
  detail: string;
  error_code: string;
  correlation_id?: string | null;
  errors?: Array<{ loc: string[]; msg: string; type: string }> | null;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  has_next: boolean;
}

export interface WorkspaceSummary {
  id: string;
  name: string;
  slug: string;
  workspace_role: string;
}

export interface UserResponse {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

export interface UserProfileResponse extends UserResponse {
  workspaces: WorkspaceSummary[];
}

export interface TokenPairResponse {
  access_token: string;
  refresh_token: string;
  token_type: 'bearer';
  expires_in: number;
  user: UserResponse;
}

export interface DocumentResponse {
  id: string;
  workspace_id: string;
  uploaded_by: string;
  document_family_id: string;
  version_number: number;
  is_latest: boolean;
  visibility: DocumentVisibility;
  filename: string;
  mime_type: string;
  sha256_hash: string;
  file_size_bytes: number;
  status: DocumentStatus;
  chunk_count: number;
  error_message?: string | null;
  deduplicated: boolean;
  created_at: string;
  updated_at: string;
}

export interface CreateResearchRunRequest {
  title: string;
  prompt: string;
  execution_mode: ExecutionMode;
  research_depth: ResearchDepth;
  attached_document_ids: string[];
  allow_external_search: boolean;
  allow_workspace_rag_fallback: boolean;
  llm_provider: LLMProviderOverride;
}

export interface ResearchSessionSummary {
  session_id: string;
  request_id: string;
  workspace_id: string;
  title: string;
  execution_mode: ExecutionMode;
  research_depth: ResearchDepth;
  status: string;
  current_stage: string;
  attempt_number: number;
  self_correction_count: number;
  human_revision_count: number;
  version: number;
  error_summary?: string | null;
  created_at: string;
  started_at?: string | null;
  completed_at?: string | null;
}

export interface EvaluationSummary {
  id: string;
  iteration_number: number;
  grounding_score: number;
  completeness_score: number;
  consistency_score: number;
  overall_score: number;
  passed: boolean;
  fact_check_summary: Record<string, number>;
  revision_instructions?: string | null;
  evaluated_at: string;
}

export interface CitationSummary {
  id: string;
  citation_code: string;
  source_type: string;
  document_id?: string | null;
  knowledge_id?: string | null;
  external_url?: string | null;
  title: string;
  excerpt: string;
  location_meta: Record<string, unknown>;
  retrieved_at: string;
}

export interface ApprovalSummary {
  id: string;
  report_id?: string | null;
  reviewer_id: string;
  gate_type: string;
  decision: string;
  feedback?: string | null;
  decided_at: string;
}

export interface RunEventResponse {
  seq: number;
  event_type: string;
  payload_json: Record<string, unknown>;
  created_at: string;
}

export interface ReportSummaryRef {
  id: string;
  report_version: number;
  title: string;
  executive_summary: string;
  approval_status: string;
  version: number;
  created_at: string;
}

export interface ResearchPlanView {
  objective?: string;
  sub_questions?: Array<{
    question_id: string;
    question: string;
    target_tracks: string[];
    priority?: string;
    required?: boolean;
  }>;
  required_tracks?: string[];
  estimated_complexity?: string;
  assumptions?: string[];
}

export interface ResearchSessionDetail extends ResearchSessionSummary {
  prompt: string;
  research_plan_json?: ResearchPlanView | null;
  hitl_gate: string;
  escalation_reason?: string | null;
  evaluations: EvaluationSummary[];
  latest_report?: ReportSummaryRef | null;
  citations: CitationSummary[];
  approvals: ApprovalSummary[];
  latest_events: RunEventResponse[];
}

export interface AgentExecutionResponse {
  id: string;
  crew_name: string;
  agent_name: string;
  llm_model: string;
  status: string;
  iteration_count: number;
  duration_ms?: number | null;
  token_usage_json: Record<string, unknown>;
  started_at: string;
  finished_at?: string | null;
}

export interface TaskExecutionResponse {
  id: string;
  agent_execution_id: string;
  task_name: string;
  status: string;
  retry_count: number;
  tool_calls_json: Array<Record<string, unknown>>;
  output_summary_json: Record<string, unknown>;
  error_message?: string | null;
  started_at: string;
  finished_at?: string | null;
}

export interface ExecutionTimelineResponse {
  session_id: string;
  agent_executions: AgentExecutionResponse[];
  task_executions: TaskExecutionResponse[];
  run_events: RunEventResponse[];
}

export interface HITLDecisionRequest {
  gate_type: 'plan_approval' | 'report_approval';
  decision: 'approved' | 'rejected';
  rejection_mode?: 'request_revision' | 'terminal_reject';
  feedback?: string;
  target_section_id?: string;
  expected_version: number;
}

export interface ResearchReportResponse {
  id: string;
  session_id: string;
  workspace_id: string;
  report_version: number;
  title: string;
  executive_summary: string;
  structured_payload: {
    methodology?: string;
    sections?: Array<{
      section_id: string;
      title: string;
      markdown_body: string;
      citation_ids?: string[];
    }>;
    limitations?: string[];
    citations?: Array<{
      citation_id: string;
      source_type: string;
      source_ref: string;
      title: string;
      excerpt: string;
      location?: string | null;
    }>;
    [key: string]: unknown;
  };
  markdown_content: string;
  citations: CitationSummary[];
  approval_status: string;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeEntryResponse {
  id: string;
  workspace_id: string;
  source_session_id?: string | null;
  topic: string;
  claim_text: string;
  confidence_score: number;
  status: KnowledgeStatus;
  qdrant_point_id: string;
  provenance_json: Record<string, unknown>;
  verified_at: string;
}

export interface UpdateKnowledgeRequest {
  claim_text?: string;
  topic?: string;
  status?: KnowledgeStatus;
}

export interface RuntimeConfigSummary {
  env: string;
  llm_provider: 'ollama' | 'groq' | 'hybrid';
  ollama_default_model: string;
  ollama_fast_model: string;
  ollama_embedding_model: string;
  ollama_embedding_dim: number;
  groq_default_model: string;
  groq_fast_model: string;
  allow_cloud_llm_with_private_docs: boolean;
  allow_self_approval: boolean;
  require_approval_for_export: boolean;
  max_self_correction_iterations: number;
  max_hitl_revisions: number;
  eval_min_grounding_score: number;
  eval_min_completeness_score: number;
  eval_min_consistency_score: number;
  eval_min_overall_score: number;
  eval_max_contradicted_claims: number;
  eval_max_unverified_critical: number;
  max_upload_size_mb?: number | null;
  reranker_mode?: string | null;
  hitl_approval_timeout_hours?: number | null;
  hitl_auto_expire?: boolean | null;
  rate_limit_enabled?: boolean | null;
  rate_limit_requests_per_minute?: number | null;
  otel_enabled?: boolean | null;
  langfuse_enabled?: boolean | null;
  groq_configured?: boolean | null;
}

export interface ThresholdOverrideRequest {
  max_self_correction_iterations?: number;
  max_hitl_revisions?: number;
  eval_min_grounding_score?: number;
  eval_min_completeness_score?: number;
  eval_min_consistency_score?: number;
  eval_min_overall_score?: number;
  eval_max_contradicted_claims?: number;
  eval_max_unverified_critical?: number;
  require_approval_for_export?: boolean;
}
